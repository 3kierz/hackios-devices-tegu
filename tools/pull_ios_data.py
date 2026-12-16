#!/usr/bin/env python3
"""
tools/pull_ios_data.py: after a HakiOS run, back in Android (root), iOS's data volume (/private/var) off the phone --
only its used blocks -- into a local image, and iOS's own logs out of it.

iOS's /private/var is an HFSX volume in the second half of the phone's `darwin` partition (from 4 KB block 4194304:
u-boot's hakios_zuma_ufs.c, var_hfs=ufs_darwin_data). It holds what the console cannot show: crash reports with the
exception text (Library/Logs/CrashReporter), and the system log logd keeps (db/diagnostics, .tracev3).

  tools/pull_ios_data.py [OUTDIR]      -> OUTDIR/var.img (sparse, 16 GB apparent) and OUTDIR/files/... extracted
                                          (default ~/tegu/iosdata); prints the newest crash reports' exception text

Needs root on Android (Magisk), adb, and 7z here (it reads HFS+).
"""
import json, os, struct, subprocess, sys

DARWIN = '/dev/block/by-name/darwin'
FIRST = 4194304                     # the data volume's first 4 KB block in the partition
BS = 4096
WANT = ['mobile/Library/Logs/CrashReporter', 'root/Library/Logs/CrashReporter', 'logs/CrashReporter',
        'db/diagnostics', 'mobile/Library/Logs/com.apple.itunesstored', 'db/analyticsd']


def phone(cmd, inp=None):
    return subprocess.run(['adb', 'exec-out', "su -c '%s'" % cmd], input=inp, capture_output=True, check=True).stdout


def read_blocks(start, count):
    return phone('dd if=%s bs=%d skip=%d count=%d 2>/dev/null' % (DARWIN, BS, FIRST + start, count))


def main():
    out = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else '~/tegu/iosdata')
    os.makedirs(out, exist_ok=True)
    hdr = read_blocks(0, 1)[1024:1536]
    if hdr[:2] not in (b'H+', b'HX'):
        sys.exit('pull_ios_data: no HFS+ volume header at the data volume (%r)' % hdr[:2])
    bsize, total, free = struct.unpack('>III', hdr[40:52])
    assert bsize == BS, bsize
    # the allocation file: a bit a block, most significant first; its extents in the header (fork at 0x70)
    ext = [struct.unpack('>II', hdr[0x70 + 16 + 8 * i:0x70 + 24 + 8 * i]) for i in range(8)]
    bitmap = b''.join(read_blocks(s, n) for s, n in ext if n)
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
    data = phone('sh /data/local/tmp/pull_ios_data.sh')
    if len(data) != nblocks * BS:
        sys.exit('pull_ios_data: got %d bytes, wanted %d' % (len(data), nblocks * BS))
    img = os.path.join(out, 'var.img')
    with open(img, 'wb') as f:
        f.truncate(total * BS)
        pos = 0
        for s, e in used:
            f.seek(s * BS)
            f.write(data[pos:pos + (e - s) * BS])
            pos += (e - s) * BS
    print('pull_ios_data: %s written' % img, flush=True)
    files = os.path.join(out, 'files')
    subprocess.run(['rm', '-rf', files])
    for w in WANT:
        subprocess.run(['7z', 'x', '-y', '-o' + files, img, '*/' + w + '/*', '-r'], capture_output=True)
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
