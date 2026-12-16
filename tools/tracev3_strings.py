#!/usr/bin/env python3
"""
tools/tracev3_strings.py: the text in iOS's system log files (db/diagnostics/**/*.tracev3), uncompressed, as
`strings` would show it -- without a full unified-log parser and without the format strings (uuidtext): what a
process logged as an argument (an exception's reason, a path, an error) is there as it was.

  tools/tracev3_strings.py [-n MINLEN] [-g REGEX] FILE.tracev3|DIR...

Each line: the file, then the text. The chunks are LZ4 blocks in Apple's "bv41" frames (bv4- uncompressed, bv4$ ends).
"""
import os, re, struct, sys


def lz4_block(src, size):
    out = bytearray()
    i = 0
    while i < len(src):
        token = src[i]; i += 1
        n = token >> 4
        if n == 15:
            while True:
                b = src[i]; i += 1; n += b
                if b != 255:
                    break
        out += src[i:i + n]; i += n
        if i >= len(src) or len(out) >= size:
            break
        off = src[i] | src[i + 1] << 8; i += 2
        m = token & 15
        if m == 15:
            while True:
                b = src[i]; i += 1; m += b
                if b != 255:
                    break
        m += 4
        start = len(out) - off
        for k in range(m):
            out.append(out[start + k])
    return bytes(out)


def frames(data):
    for m in re.finditer(rb'bv4[1\-]', data):
        i = m.start()
        kind = data[i + 3:i + 4]
        if kind == b'1':
            size, csize = struct.unpack('<II', data[i + 4:i + 12])
            try:
                yield lz4_block(data[i + 12:i + 12 + csize], size)
            except IndexError:
                pass
        else:
            size, = struct.unpack('<I', data[i + 4:i + 8])
            yield data[i + 8:i + 8 + size]


def main():
    args = sys.argv[1:]
    minlen, rx = 6, None
    while args and args[0] in ('-n', '-g'):
        if args[0] == '-n':
            minlen = int(args[1])
        else:
            rx = re.compile(args[1], re.I)
        args = args[2:]
    paths = []
    for a in args:
        if os.path.isdir(a):
            for r, _, ns in os.walk(a):
                paths += [os.path.join(r, n) for n in ns if n.endswith('.tracev3')]
        else:
            paths.append(a)
    pat = re.compile(rb'[\x20-\x7e]{%d,}' % minlen)
    for p in sorted(paths):
        data = open(p, 'rb').read()
        for chunk in frames(data):
            for s in pat.findall(chunk):
                t = s.decode()
                if rx is None or rx.search(t):
                    print('%s: %s' % (os.path.relpath(p), t))


if __name__ == '__main__':
    main()
