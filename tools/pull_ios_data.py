#!/usr/bin/env python3
"""
tools/pull_ios_data.py: after a HakiOS run, back in Android (root), iOS's data volume (/private/var) off the phone --
only its used blocks -- into a local image, and iOS's own logs out of it.

iOS's /private/var is an HFSX volume in the second half of the phone's `darwin` partition (from 4 KB block 4194304:
u-boot's hakios_zuma_ufs.c, var_hfs=ufs_darwin_data). It holds what the console cannot show: crash reports with the
exception text (Library/Logs/CrashReporter), the system log logd keeps (db/diagnostics, .tracev3), and HakiOS's own:
each boot's whole console log (Media/hakios-boot/boot-N.log) and the kernel's (Media/hakios-klog).

  tools/pull_ios_data.py [OUTDIR]      -> OUTDIR/var.img (sparse, 16 GB apparent) and OUTDIR/files/... extracted
                                          (default ~/tegu/iosdata); prints the newest crash reports' exception text

(2026-12-20) A run ended by a reset leaves the volume's newest metadata in its journal only: the journal is replayed
over what is read (tools/hfs_journal.py), as the kernel does when it mounts the volume -- before that, the blocks the
newest files had been given were free in the bitmap and not read, and their sizes were old. The files are taken out
by tools/hfs_files.py with every extent: 7z gave a file whose extents go beyond the catalog record's eight as empty
(boot-1.log, the run's .tracev3).

Needs root on Android (Magisk) and adb. (The .tracev3 chunks of iOS 27 are LZBITMAP version 0x0c, "ZBM\\x0c", which
tools/tracev3_strings.py does not read yet.)
"""
import json, os, struct, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hfs_files      # noqa: E402
import hfs_journal    # noqa: E402

DARWIN = '/dev/block/by-name/darwin'
FIRST = 4194304                     # the data volume's first 4 KB block in the partition
BS = 4096
WANT = ['mobile/Library/Logs/CrashReporter', 'root/Library/Logs/CrashReporter', 'logs/CrashReporter',
        'db/diagnostics', 'mobile/Library/Logs/com.apple.itunesstored', 'db/analyticsd',
        'mobile/Media/hakios-boot', 'mobile/Media/hakios-klog',  # the console log of each boot (init.c), the kernel's
        'db/uuidtext',        # the system log's format strings (tools/tracev3_log.py): 230 MB, the shared cache's most
        # the Metal plug-in's Mali shader cache (KEY.prog: the next image's seed, userland/hakios-metal-cache-mali) and
        # the programs it wrote down for the PC to compile (jobs/KEY.job, boot-arg metal_jobs: mali_job_host)
        'mobile/Library/Caches/com.hakios.metal-mali', 'tmp/com.hakios.metal-mali']


def phone(cmd, inp=None):
    return subprocess.run(['adb', 'exec-out', "su -c '%s'" % cmd], input=inp, capture_output=True, check=True).stdout


def read_blocks(start, count):
    return phone('dd if=%s bs=%d skip=%d count=%d 2>/dev/null' % (DARWIN, BS, FIRST + start, count))


def main():
    out = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else '~/tegu/iosdata')
    os.makedirs(out, exist_ok=True)
    first = read_blocks(0, 1)
    if first[1024:1026] not in (b'H+', b'HX'):
        sys.exit('pull_ios_data: no HFS+ volume header at the data volume (%r)' % first[1024:1026])
    # the journal: what it holds is newer than the blocks' own places (the volume header among them)
    journal = {}
    where = hfs_journal.journal_location(first[1024:1536], lambda n: read_blocks(n, 1))
    if where is not None:
        writes, said = hfs_journal.replay(read_blocks(where[0] // BS, where[1] // BS))
        journal = hfs_journal.blocks(writes, BS, lambda n: read_blocks(n, 1))
        print('pull_ios_data: the journal: %s (%d blocks)' % (said, len(journal)), flush=True)
    hdr = journal.get(0, first)[1024:1536]
    bsize, total, free = struct.unpack('>III', hdr[40:52])
    assert bsize == BS, bsize
    # the allocation file: a bit a block, most significant first; its extents in the header (fork at 0x70)
    ext = [struct.unpack('>II', hdr[0x70 + 16 + 8 * i:0x70 + 24 + 8 * i]) for i in range(8)]
    bitmap = bytearray()
    for s, n in ext:
        if n:
            part = bytearray(read_blocks(s, n))
            for k in range(n):
                if s + k in journal:
                    part[k * BS:(k + 1) * BS] = journal[s + k]
            bitmap += part
    used = []
    for blk in range(total):
        if bitmap[blk >> 3] & (0x80 >> (blk & 7)):
            if used and used[-1][1] >= blk - 64:          # gaps under 256 KB: read through them
                used[-1][1] = blk + 1
            else:
                used.append([blk, blk + 1])
    nblocks = sum(e - s for s, e in used)
    print('pull_ios_data: %d of %d blocks used (%d MB in %d runs); reading' % (total - free, total,
          nblocks * BS >> 20, len(used)), flush=True)
    # one adb stream: a script on the phone that dd's each run in order
    script = ''.join('dd if=%s bs=%d skip=%d count=%d 2>/dev/null\n' % (DARWIN, BS, FIRST + s, e - s) for s, e in used)
    subprocess.run(['adb', 'shell', 'cat > /data/local/tmp/pull_ios_data.sh'], input=script.encode(), check=True)
    # streamed into the image run by run: the whole volume in memory (1.3 GB, 2026-12-20) was more than this machine had
    img = os.path.join(out, 'var.img')
    stream = subprocess.Popen(['adb', 'exec-out', "su -c 'sh /data/local/tmp/pull_ios_data.sh'"], stdout=subprocess.PIPE)
    got = 0
    with open(img, 'wb') as f:
        f.truncate(total * BS)
        for s, e in used:
            f.seek(s * BS)
            left = (e - s) * BS
            while left:
                chunk = stream.stdout.read(min(left, 1 << 20))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
                got += len(chunk)
            if left:
                break
        for n, data in journal.items():                 # the journal's blocks over their old contents
            f.seek(n * BS)
            f.write(data)
    stream.stdout.close()
    stream.wait()
    if got != nblocks * BS:
        sys.exit('pull_ios_data: got %d bytes, wanted %d' % (got, nblocks * BS))
    print('pull_ios_data: %s written' % img, flush=True)
    files = os.path.join(out, 'files')
    subprocess.run(['rm', '-rf', files])
    count = 0
    with open(img, 'rb') as f:
        def read(start, n):
            f.seek(start * BS)
            return f.read(n * BS)
        volume = hfs_files.Volume(read)
        for entry in volume.files:
            if not any(entry['path'] == w or entry['path'].startswith(w + '/') for w in WANT):
                continue
            data = b''.join(read(s, n) for s, n in entry['extents'])[:entry['size']]
            path = os.path.join(files, entry['path'])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as o:
                o.write(data)
            os.utime(path, (entry['modified'], entry['modified']))
            count += 1
    print('pull_ios_data: %d files in %s' % (count, files))
    reports = []
    for root, _, names in os.walk(files):
        for n in names:
            if n.endswith('.ips'):
                p = os.path.join(root, n)
                reports.append((os.path.getmtime(p), p))
    print('pull_ios_data: %d crash reports in %s' % (len(reports), files))
    for _, p in sorted(reports)[-12:]:
        text = open(p, errors='replace').read()
        head, _, body = text.partition('\n')
        try:
            j = json.loads(body)
        except ValueError:
            j = {}
        exc = j.get('exception') if isinstance(j.get('exception'), dict) else {}
        asi = j.get('asi') or j.get('crashInfo') or {}
        print('--- %s\n    %s %s; %s' % (os.path.relpath(p, files), exc.get('type', ''), exc.get('signal', ''),
              json.dumps(asi)[:600]))


if __name__ == '__main__':
    main()
