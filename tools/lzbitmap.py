#!/usr/bin/env python3
"""
tools/lzbitmap.py: Apple's LZBITMAP, the version iOS 27's system log is compressed with ("ZBM\\x0c": the chunksets,
tag 0x600d, of db/diagnostics/**/*.tracev3).

  lzbitmap.decompress(data) -> bytes

(2026-12-20) Worked out from libzbitmap.c (Corellium, xnu-deps/build/lzbitmap), which reads version 0x09 ("ZBM\\x09",
APFS) and stops partway through a version 0x0c stream. The stream is "ZBM" and the version, then chunks. Each chunk
has a header of 24-bit little-endian numbers: its length, the length it comes out at (at most 0x8000; 0: the end), and
for a compressed chunk the offsets of three areas. A chunk that is its length plus 6 is stored as it is. Otherwise:

  - The literals start at byte 15; the periods (the distance a copy is taken from) at the first offset; masks at the
    second; mask numbers, a nibble each, low nibble first, at the third. The chunk's last 17 bytes are a table of 13
    masks: 10 bits each, least significant first, 8 of mask and 2 of period byte count.
  - Each 8 bytes of output have a nibble, with no repeat counts (version 0x09 has them, and 12 table masks): 0, 1 and
    2 take the next mask from the second area, with that many bytes of a new period from the first; 3 to 15 take
    table mask 0 to 12, with as many period bytes as the table says.
  - A mask's set bits take the next literal; its clear bits copy the byte one period back. The period starts at 8,
    and a period can reach into the chunks before.

That reading uses up each area exactly, to the byte: checked on every chunk of 212 chunksets (13 MB) of a run's log.
"""
import sys

u24 = lambda b, i: b[i] | b[i + 1] << 8 | b[i + 2] << 16


def decompress(data):
    """The whole of a "ZBM\\x0c" stream, decompressed. ValueError if it is not one, or is damaged."""
    if data[:3] != b'ZBM' or len(data) < 4:
        raise ValueError('not LZBITMAP: %r' % data[:4])
    if data[3] != 0x0c:
        raise ValueError('LZBITMAP version %#x: only 0x0c is read here (libzbitmap.c reads 0x09)' % data[3])
    out = bytearray()
    p = 4
    while p + 6 <= len(data):
        length, size = u24(data, p), u24(data, p + 3)
        if size == 0:
            return bytes(out)
        if length < 6 or p + length > len(data):
            raise ValueError('a chunk at %d of %d bytes, past the end' % (p, length))
        c = data[p:p + length]
        if length == size + 6:
            out += c[6:]
        else:
            m1, m2, m3 = u24(c, 6), u24(c, 9), u24(c, 12)
            if not 15 <= m1 <= m2 <= m3 <= length - 17:
                raise ValueError('a chunk at %d with its areas out of order' % p)
            bits = int.from_bytes(c[length - 17:], 'little')
            table = [((bits >> (10 * i)) & 0xff, (bits >> (10 * i + 8)) & 3) for i in range(13)]
            data_at, p1, p2, period, end = 15, m1, m2, 8, len(out) + size
            for op in range((size + 7) // 8):
                v = c[m3 + op // 2]
                n = (v >> 4) if op & 1 else (v & 15)
                if n >= 3:
                    mask, pb = table[n - 3]
                else:
                    mask, pb = c[p2], n
                    p2 += 1
                if pb:
                    period = int.from_bytes(c[p1:p1 + pb], 'little')
                    p1 += pb
                for i in range(min(8, end - len(out))):
                    if mask >> i & 1:
                        out.append(c[data_at])
                        data_at += 1
                    else:
                        if not 0 < period <= len(out):
                            raise ValueError('a period of %d at %d' % (period, len(out)))
                        out.append(out[-period])
            if (data_at, p1, p2) != (m1, m2, m3):
                raise ValueError('a chunk at %d not used up exactly' % p)
        p += length
    raise ValueError('no end chunk')


if __name__ == '__main__':
    sys.stdout.buffer.write(decompress(open(sys.argv[1], 'rb').read()))
