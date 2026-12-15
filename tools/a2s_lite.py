#!/usr/bin/env python3
# usage: a2s_lite.py CACHE SLIDE STACKFILE -- names for "ustacks:  thread T: addr..." lines, mmap'd, symbols only where needed
import glob, mmap, re, struct, sys, bisect, os
LC_SEGMENT_64, LC_SYMTAB, N_STAB, N_TYPE, N_SECT = 0x19, 0x2, 0xe0, 0x0e, 0x0e
path, slide, stackfile = sys.argv[1], int(sys.argv[2], 16), sys.argv[3]
files = [path] + sorted(f for f in glob.glob(path + '.*') if not f.endswith(('.pickle', '.json', '.atlas')))
maps, blobs = [], {}
for f in files:
    fd = open(f, 'rb'); m = mmap.mmap(fd.fileno(), 0, access=mmap.ACCESS_READ); blobs[f] = m
    if m[:6] != b'dyld_v': continue
    mo, mc = struct.unpack_from('<II', m, 0x10)
    for i in range(mc):
        a, s, o = struct.unpack_from('<QQQ', m, mo + 32 * i); maps.append((a, s, f, o))
def at(addr, n):
    for a, s, f, o in maps:
        if a <= addr < a + s: return blobs[f][o + addr - a:o + addr - a + n]
main = blobs[path]
io, ic = struct.unpack_from('<II', main, 0x1c0)
if ic == 0:  # newer header: imagesOffset/Count at 0x1c0 may be 0; try 0x18
    io, ic = struct.unpack_from('<II', main, 0x18)
images = []
for i in range(ic):
    addr, _m, _i, po = struct.unpack_from('<QQQI', main, io + 32 * i)
    images.append((addr, main[po:main.find(b'\0', po)].decode()))
def parse(addr):
    hdr = at(addr, 32)
    if not hdr or struct.unpack_from('<I', hdr)[0] != 0xfeedfacf: return None
    ncmds, sz = struct.unpack_from('<II', hdr, 16); cmds = at(addr + 32, sz)
    text = le = st = None; p = 0
    for _ in range(ncmds):
        c, s = struct.unpack_from('<II', cmds, p)
        if c == LC_SEGMENT_64:
            seg = cmds[p+8:p+24].rstrip(b'\0').decode(); va, vs, fo = struct.unpack_from('<QQQ', cmds, p+24)
            if seg == '__TEXT': text = (va, vs)
            elif seg == '__LINKEDIT': le = (va, fo)
        elif c == LC_SYMTAB: st = struct.unpack_from('<IIII', cmds, p+8)
        p += s
    return text, le, st
ranges = []
for addr, name in images:
    r = parse(addr)
    if r and r[0]: ranges.append((r[0][0], r[0][0] + r[0][1], os.path.basename(name), r))
ranges.sort(); starts = [r[0] for r in ranges]; symcache = {}
def syms(idx):
    if idx in symcache: return symcache[idx]
    _, _, _, (text, le, st) = ranges[idx]; out = []
    if st and le:
        so, ns, sto, ss = st
        nl = at(le[0] + so - le[1], 16 * ns); strs = at(le[0] + sto - le[1], ss)
        if nl and strs:
            for k in range(ns):
                sx, t, _s, _d, v = struct.unpack_from('<IBBHQ', nl, 16 * k)
                if t & N_STAB or (t & N_TYPE) != N_SECT or not (text[0] <= v < text[0] + text[1]): continue
                out.append((v, strs[sx:strs.find(b'\0', sx)].decode(errors='replace')))
    out.sort(); symcache[idx] = ([a for a, _ in out], out); return symcache[idx]
def name(a):
    u = a - slide; i = bisect.bisect_right(starts, u) - 1
    if i < 0 or u >= ranges[i][1]: return f'{a:#x} (not in the cache)'
    addrs, out = syms(i); j = bisect.bisect_right(addrs, u) - 1
    if j >= 0: return f'{ranges[i][2]}: {out[j][1]} + {u - addrs[j]:#x}'
    return f'{ranges[i][2]} + {u - ranges[i][0]:#x}'
for line in open(stackfile, errors='replace'):
    m = re.search(r'thread (0x[0-9a-f]+)[^:]*: (.*)', line)
    if not m: continue
    print('thread', m.group(1))
    for d, t in enumerate(m.group(2).split()):
        if d == 1: continue
        print('   ', name(int(t, 16)))
