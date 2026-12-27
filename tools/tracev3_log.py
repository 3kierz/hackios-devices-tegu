#!/usr/bin/env python3
"""
tools/tracev3_log.py: iOS's system log (db/diagnostics/**/*.tracev3) as text, each message made whole with its format
string, as `log show` would: the format strings are not in the log, they are in db/uuidtext -- dsc/<UUID> for the
shared cache, XX/<rest of the UUID> for each executable -- which logd keeps on the same data volume.

  tools/tracev3_log.py [-u UUIDTEXT] [-g REGEX] [-b BOOT] [-a] FILE.tracev3|DIR...

Each line: seconds since boot, pid and process, the type, (subsystem:category), the message. UUIDTEXT: the data
volume's db/uuidtext (by default found from the files' own path: .../db/diagnostics/... -> .../db/uuidtext). -g
keeps the lines that match; -b only the files of a boot (its UUID's first hex digits: each file's boot is said on
stderr); -a also shows activities. Within a file the lines come in the order of the processes' buffers: sort them by
the first column (sort -s -n -k1,1) for the order in time.

What is read: the header (the timebase), the catalog (processes, their subsystems), chunksets (LZBITMAP "ZBM\\x0c":
iOS 27, tools/lzbitmap.py; LZ4 "bv41": before), firehose chunks' log entries with their format strings (main
executable, shared cache, the large shared cache, uuid relative) and items (numbers, strings, objects as their
descriptions; private ones as <private> unless the chunk has them), and simpledumps. Not read: statedumps, oversize
entries (<oversize>), formats that are "absolute" (<absolute>).
"""
import bisect, os, re, struct, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lzbitmap          # noqa: E402
import tracev3_strings   # noqa: E402  (its LZ4 blocks)


class Strings:
    """db/uuidtext: the shared cache's (dsc) and each executable's format strings, and the executables' paths."""

    def __init__(self, root):
        self.root = root
        self.files = {}

    def _load(self, uuid, dsc):
        key = (uuid, dsc)
        if key in self.files:
            return self.files[key]
        path = os.path.join(self.root, 'dsc', uuid.upper()) if dsc else \
            os.path.join(self.root, uuid[:2].upper(), uuid[2:].upper())
        got = None
        try:
            d = open(path, 'rb').read()
        except OSError:
            d = None
        if d is not None and dsc and d[:4] == b'hcsd':
            major, minor, nranges, nuuids = struct.unpack('<HHII', d[4:16])
            ranges, images = [], []
            if major == 2:
                for i in range(nranges):
                    off, data, size, idx = struct.unpack('<QIIQ', d[16 + 24 * i:40 + 24 * i])
                    ranges.append((off, data, size, idx))
                q = 16 + 24 * nranges
                for i in range(nuuids):
                    toff, tsize, u, poff = struct.unpack('<QI16sI', d[q + 32 * i:q + 32 * (i + 1)])
                    images.append((toff, tsize, u.hex(), poff))
            else:
                for i in range(nranges):
                    idx, off, data, size = struct.unpack('<IIII', d[16 + 16 * i:32 + 16 * i])
                    ranges.append((off, data, size, idx))
                q = 16 + 16 * nranges
                for i in range(nuuids):
                    toff, tsize, u, poff = struct.unpack('<II16sI', d[q + 28 * i:q + 28 * (i + 1)])
                    images.append((toff, tsize, u.hex(), poff))
            ranges.sort()
            got = ('dsc', d, ranges, [r[0] for r in ranges], images)
        elif d is not None and not dsc and len(d) >= 16 and struct.unpack('<I', d[:4])[0] == 0x66778899:
            n, = struct.unpack('<I', d[12:16])
            entries, at = [], 16 + 8 * n
            for i in range(n):
                start, size = struct.unpack('<II', d[16 + 8 * i:24 + 8 * i])
                entries.append((start, at, size))
                at += size
            path_at = d[at:].split(b'\0')[0].decode(errors='replace')
            got = ('exe', d, entries, path_at)
        self.files[key] = got
        return got

    @staticmethod
    def _cstring(d, at, limit):
        end = d.find(b'\0', at, limit if limit > at else len(d))
        return d[at:end if end >= 0 else limit].decode(errors='replace')

    def format(self, uuid, offset, dsc):
        f = self._load(uuid, dsc)
        if f is None:
            return None
        if f[0] == 'dsc':
            _, d, ranges, starts, _ = f
            i = bisect.bisect_right(starts, offset) - 1
            if i >= 0:
                off, data, size, _ = ranges[i]
                if offset < off + size:
                    return self._cstring(d, data + offset - off, data + size)
            return None
        _, d, entries, _ = f
        for start, at, size in entries:
            if start <= offset < start + size:
                return self._cstring(d, at + offset - start, at + size)
        return None

    def path(self, uuid):
        f = self._load(uuid, False)
        return f[3] if f else None


class Catalog:
    def __init__(self, c):
        sso, pio, npi, sco, nsc = struct.unpack('<5H', c[:10])
        self.uuids = [c[24 + 16 * i:40 + 16 * i].hex() for i in range(sso // 16)]
        strings = c[24 + sso:24 + pio]
        text = lambda o: strings[o:strings.find(b'\0', o)].decode(errors='replace')
        self.procs = {}
        q = 24 + pio
        for _ in range(npi):
            idx, _, mu, du, fp, sp, pid, euid, _, nuu, _ = struct.unpack('<4HQ6I', c[q:q + 40])
            q += 40
            images = []
            for _ in range(nuu):
                size, _, ui, lo, hi = struct.unpack('<IIHIH', c[q:q + 16])
                images.append((ui, lo | hi << 32, size))
                q += 16
            ns, _ = struct.unpack('<II', c[q:q + 8])
            q += 8
            subs = {}
            for _ in range(ns):
                ident, so, co = struct.unpack('<3H', c[q:q + 6])
                subs[ident] = (text(so), text(co))
                q += 6
            q = 24 + (((q - 24) + 7) & ~7)
            self.procs[(fp, sp)] = dict(pid=pid, euid=euid, main=self.uuids[mu] if mu < len(self.uuids) else None,
                                         dsc=self.uuids[du] if du < len(self.uuids) else None, subs=subs, images=images)


CONV = re.compile(r'%(\{[^}]*\})?([-+ #0\']*)(\*|\d+)?(?:\.(\*|\d+))?(hh|h|ll|l|j|z|t|L|q)?([diouxXeEfFgGaAcCsSpP@%])')
TYPES = {0: 'Default', 1: 'Info', 2: 'Debug', 0x10: 'Error', 0x11: 'Fault'}


def items_of(body, priv):
    """A log entry's items: (type, value), value an int, bytes, or None (private)."""
    if len(body) < 2:
        return []
    count = body[1]
    heads, q = [], 2
    for _ in range(count):
        t, size = body[q], body[q + 1]
        heads.append((t, body[q + 2:q + 2 + size]))
        q += 2 + size
    area = body[q:]
    out = []
    for t, v in heads:
        kind = t & 0xf0
        if kind in (0x00, 0x10):
            out.append((t, int.from_bytes(v, 'little') if v else None))
        else:
            if len(v) < 4:
                out.append((t, None))
                continue
            off, size = struct.unpack('<HH', v[:4])
            src = priv if t & 1 else area
            if (t & 0x0f) in (1, 5) and priv is None or src is None or size == 0 and t & 1:
                out.append((t, None))
            else:
                out.append((t, bytes(src[off:off + size])))
    return out


def render(fmt, items):
    it = iter(items)

    def nxt():
        return next(it, (None, None))

    def one(m):
        dec, flags, width, prec, length, conv = m.groups()
        if conv == '%':
            return '%'
        if width == '*':
            nxt()
        if prec == '*':
            nxt()
        t, v = nxt()
        if t is None:
            return '<?>'
        if v is None:
            return '<private>'
        dec = (dec or '').lower()
        if isinstance(v, bytes):
            if conv in 'sS@':
                return v.rstrip(b'\0').decode(errors='replace')
            return v.hex()
        if 'bool' in dec:
            return ('YES' if 'BOOL' in (m.group(1) or '') else 'true') if v else ('NO' if 'BOOL' in (m.group(1) or '') else 'false')
        if conv in 'di':
            bits = 64 if length in ('l', 'll', 'j', 'z', 't', 'q') else 32
            v &= (1 << bits) - 1
            if v >> (bits - 1):
                v -= 1 << bits
            return str(v)
        if conv == 'u':
            return str(v)
        if conv in 'xX':
            return ('%x' if conv == 'x' else '%X') % v if not flags or '#' not in flags else ('%#x' % v)
        if conv in 'pP':
            return '0x%x' % v
        if conv == 'o':
            return '%o' % v
        if conv in 'cC':
            return chr(v & 0x10ffff)
        if conv in 'eEfFgGaA':
            return '%g' % struct.unpack('<d', struct.pack('<Q', v & (1 << 64) - 1))[0]
        if conv in 'sS@':
            return '<%#x>' % v
        return str(v)

    try:
        return CONV.sub(one, fmt)
    except Exception as e:      # noqa: BLE001 -- one odd entry is not the file
        return fmt + ' <%s>' % e


def firehose(ch, cat, strings, ns, show_all, out):
    fp, sp, _, _, _, pub_size, priv_voff, _, _, _, base = struct.unpack('<QIBBHHHHBBQ', ch[:32])
    proc = cat.procs.get((fp, sp)) if cat else None
    public = ch[32:32 + pub_size - 16]
    privarea = ch[len(ch) - (0x1000 - priv_voff):] if priv_voff and priv_voff < 0x1000 else None
    pid = proc['pid'] if proc else -1
    name = '?'
    if proc and proc['main']:
        path = strings.path(proc['main'])
        name = os.path.basename(path) if path else proc['main'][:8]
    p = 0
    while p + 24 <= len(public):
        act, ltype, flags, loc, tid, dlo, dhi, dsize = struct.unpack('<BBHIQIHH', public[p:p + 24])
        if act == 0:
            break
        body = public[p + 24:p + 24 + dsize]
        p = (p + 24 + dsize + 7) & ~7
        t = (base + dlo + (dhi << 32)) * ns / 1e9
        if act != 4 and not show_all:
            continue
        try:
            q = 0
            if act == 4:
                if flags & 0x1:
                    q += 8
                priv = None
                if flags & 0x100:
                    po, ps = struct.unpack('<HH', body[q:q + 4])
                    q += 4
                    if privarea is not None and po >= priv_voff:
                        priv = privarea[po - priv_voff:po - priv_voff + ps]
                q += 4                                  # the caller's pc
            elif act == 2:                              # an activity: its id, sentinel, (unique pid), pc
                q += 8
                if flags & 0x10:
                    q += 8
                if flags & 0x1:
                    q += 8
                if flags & 0x200:
                    q += 8
                q += 4
                priv = None
            else:
                continue
            kind = flags & 0xe
            large = big = 0
            uuid = proc['dsc'] if proc and kind in (0x4, 0xc) else (proc['main'] if proc else None)
            if kind == 0xc:
                if flags & 0x20:
                    large, = struct.unpack('<H', body[q:q + 2]); q += 2
                big, = struct.unpack('<H', body[q:q + 2]); q += 2
            elif kind == 0x8:
                if flags & 0x20:
                    q += 2
                q += 2
                uuid = None
            elif kind in (0x2, 0x4):
                if flags & 0x20:
                    large, = struct.unpack('<H', body[q:q + 2]); q += 2
            elif kind == 0xa:
                uuid = body[q:q + 16].hex(); q += 16
            sub = ''
            if act == 4 and flags & 0x200:
                sid, = struct.unpack('<H', body[q:q + 2]); q += 2
                if proc and sid in proc['subs']:
                    sub = '(%s:%s) ' % proc['subs'][sid]
            if act == 4 and flags & 0x400:
                q += 1
            oversize = act == 4 and flags & 0x800
            if oversize:
                q += 2
            if uuid is None:
                text = '<absolute %#x>' % loc
            else:
                dsc = kind in (0x4, 0xc)
                fmt = None
                for off in ([(big << 31) | loc, (large << 32) | loc, (large << 31) | loc] if kind == 0xc else
                            [(large << 31) | loc, (large << 32) | loc] if large else [loc]):
                    fmt = strings.format(uuid, off, dsc)
                    if fmt is not None:
                        break
                if fmt is None:
                    text = '<no format %#x in %s>' % (loc, uuid[:8])
                elif act == 2:
                    text = 'activity: ' + fmt
                elif oversize:
                    text = fmt + ' <oversize>'
                else:
                    text = render(fmt, items_of(body[q:], priv))
            out('%10.3f %5d %-24s %-7s %s%s' % (t, pid, name[:24], TYPES.get(ltype, ltype) if act == 4 else 'Activity', sub, text))
        except (struct.error, IndexError):
            out('%10.3f %5d %-24s ?       <an entry not read: flags %#x>' % (t, pid, name[:24], flags))


def simpledump(ch, ns, out):
    fp, sp, ct, tid, _, _, _, _, _, nmsg, ssub, smsg = struct.unpack('<QIQQIHH16s16sIII', ch[:88])
    sub = ch[88:88 + ssub].split(b'\0')[0].decode(errors='replace')
    msg = ch[88 + ssub:88 + ssub + smsg].split(b'\0')[0].decode(errors='replace')
    out('%10.3f %5s %-24s %-7s %s%s' % (ct * ns / 1e9, '', 'simpledump', '', '(%s) ' % sub if sub else '', msg))


def chunks(d):
    off = 0
    while off + 16 <= len(d):
        tag, sub, size = struct.unpack('<IIQ', d[off:off + 16])
        yield tag, sub, d[off + 16:off + 16 + size]
        off = (off + 16 + size + 7) & ~7


def boot_of(path):
    """A file's boot UUID and the wall clock (Unix seconds) at its start, from its header."""
    with open(path, 'rb') as f:
        d = f.read(4096)
    tag, _, size = struct.unpack('<IIQ', d[:16])
    h = d[16:16 + size]
    if tag != 0x1000 or len(h) < 40:
        return None, None
    i = h.find(struct.pack('<I', 0x6102))
    return (h[i + 8:i + 24].hex() if i >= 0 else None), struct.unpack('<Q', h[16:24])[0]


def read_file(path, strings, show_all, out):
    d = open(path, 'rb').read()
    ns, cat = 1.0, None
    for tag, sub, body in chunks(d):
        if tag == 0x1000:
            numer, denom = struct.unpack('<II', body[:8])
            ns = numer / denom if denom else 1.0
        elif tag == 0x600b:
            cat = Catalog(body)
        elif tag == 0x600d:
            try:
                if body[:3] == b'ZBM':
                    plain = lzbitmap.decompress(body)
                else:
                    plain = b''.join(tracev3_strings.frames(body))
            except ValueError as e:
                out('%s: a chunkset not read: %s' % (path, e))
                continue
            for t2, _, ch in chunks(plain):
                if t2 == 0x6001:
                    firehose(ch, cat, strings, ns, show_all, out)
                elif t2 == 0x6004:
                    try:
                        simpledump(ch, ns, out)
                    except struct.error:
                        pass


def main():
    args = sys.argv[1:]
    root, rx, show_all, boot = None, None, False, ''
    while args and args[0].startswith('-'):
        if args[0] == '-u':
            root = args[1]; args = args[2:]
        elif args[0] == '-b':
            boot = args[1].lower(); args = args[2:]
        elif args[0] == '-g':
            rx = re.compile(args[1]); args = args[2:]
        elif args[0] == '-a':
            show_all = True; args = args[1:]
        else:
            sys.exit(__doc__)
    paths = []
    for a in args:
        if os.path.isdir(a):
            for r, _, names in os.walk(a):
                paths += [os.path.join(r, n) for n in names if n.endswith('.tracev3')]
        else:
            paths.append(a)
    if not paths:
        sys.exit(__doc__)
    if root is None:
        p = os.path.abspath(paths[0])
        i = p.find('/db/diagnostics')
        root = (p[:i] if i >= 0 else os.path.dirname(p)) + '/db/uuidtext'
    strings = Strings(root)
    w = sys.stdout.write

    def out(line):
        line = line.replace('\n', ' \u23ce ')        # (a message of several lines: one, with the breaks shown)
        if rx is None or rx.search(line):
            w(line + '\n')
    for p in sorted(paths):
        b, wall = boot_of(p)
        sys.stderr.write('tracev3_log: %s: boot %s, from %s UTC\n' % (p, b, time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(wall or 0))))
        if b is not None and not b.startswith(boot):
            continue
        read_file(p, strings, show_all, out)


if __name__ == '__main__':
    try:
        main()
    except BrokenPipeError:
        pass
