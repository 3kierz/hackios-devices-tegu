#!/usr/bin/env python3
"""
tools/hfs_files.py: the files of an HFS+ volume image as its catalog has them -- path, size and every extent, those in
the extents overflow file too -- for reading their blocks wherever the volume is (tools/pull_ios_data.py: from the
phone). 7z gives a file whose extents do not fit the catalog record's eight as empty, and so it gave the files that
grew all through a run (boot-N.log, the system log's .tracev3, 2026-12-20).

The image's metadata should be the journal's newest (tools/hfs_journal.py): what this reads is only the catalog, the
extents overflow file and the volume header.

  tools/hfs_files.py IMAGE [TEXT...]     the files whose path has every TEXT in it: size, modification time, extents
"""
import struct
import sys
import time

HFS_EPOCH = 2082844800          # 1904-01-01 to 1970-01-01, in seconds


def fork_extents(data):
    """the eight extents of a fork data record (80 bytes): [(start block, block count), ...]"""
    return [e for e in (struct.unpack('>II', data[16 + 8 * i:24 + 8 * i]) for i in range(8)) if e[1]]


def btree_leaves(read, fork):
    """every leaf record of the B-tree in a fork (80 bytes of the volume header): (key bytes, record bytes)"""
    data = b''.join(read(s, n) for s, n in fork_extents(fork))
    if len(data) < 512:
        return
    node_size, = struct.unpack('>H', data[14 + 18:14 + 20])
    first_leaf, = struct.unpack('>I', data[14 + 10:14 + 14])
    n, seen = first_leaf, set()
    while n and n not in seen and (n + 1) * node_size <= len(data):
        seen.add(n)
        node = data[n * node_size:(n + 1) * node_size]
        flink, _, kind, _, count = struct.unpack('>IIbBH', node[:12])
        if kind != -1:
            break
        offsets = [struct.unpack('>H', node[node_size - 2 * (i + 1):node_size - 2 * i])[0] for i in range(count + 1)]
        for i in range(count):
            o = offsets[i]
            key_length, = struct.unpack('>H', node[o:o + 2])
            r = o + 2 + key_length
            r += r & 1
            yield node[o + 2:o + 2 + key_length], node[r:offsets[i + 1]]
        n = flink


class Volume:
    def __init__(self, read):
        """read(start block, count) -> bytes, from an image whose metadata is the newest"""
        header = read(0, 1)[1024:1536]
        if header[:2] not in (b'H+', b'HX'):
            raise ValueError('no HFS+ volume header')
        self.block_size, = struct.unpack('>I', header[40:44])
        self.files, folders = [], {}
        overflow = {}
        for key, rec in btree_leaves(read, header[0xC0:0xC0 + 80]):
            fork_type, file_id, start = struct.unpack('>B1xII', key[:10])
            if fork_type == 0:
                overflow.setdefault(file_id, []).append((start, [e for e in (
                    struct.unpack('>II', rec[8 * i:8 * i + 8]) for i in range(8)) if e[1]]))
        for key, rec in btree_leaves(read, header[0x110:0x110 + 80]):
            parent, name_length = struct.unpack('>IH', key[:6])
            name = key[6:6 + 2 * name_length].decode('utf-16-be', 'replace')
            kind, = struct.unpack('>h', rec[:2])
            if kind == 1:                                   # a folder
                folder_id, = struct.unpack('>I', rec[8:12])
                folders[folder_id] = (parent, name)
            elif kind == 2:                                 # a file
                file_id, = struct.unpack('>I', rec[8:12])
                modified, = struct.unpack('>I', rec[16:20])
                fork = rec[88:168]
                size, _, blocks = struct.unpack('>QII', fork[:16])
                extents = fork_extents(fork)
                for _, more in sorted(overflow.get(file_id, [])):
                    extents += more
                self.files.append({'parent': parent, 'name': name, 'id': file_id, 'size': size, 'blocks': blocks,
                                   'modified': modified - HFS_EPOCH, 'extents': extents})
        for f in self.files:
            parts, p, guard = [f['name']], f['parent'], 0
            while p in folders and p != 1 and guard < 64:
                p, name = folders[p]
                parts.append(name)
                guard += 1
            # (the last name is the volume's: the paths start below it, as the volume's mount point's do)
            f['path'] = '/'.join(reversed(parts[:-1])) if len(parts) > 1 else f['name']

    def find(self, *texts):
        return [f for f in self.files if all(t in f['path'] for t in texts)]


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__.strip().splitlines()[-1].strip())
    with open(sys.argv[1], 'rb') as img:
        def read(start, count):
            img.seek(start * 4096)
            return img.read(count * 4096)
        volume = Volume(read)
        for f in sorted(volume.find(*sys.argv[2:]), key=lambda f: f['modified']):
            have = sum(n for _, n in f['extents'])
            print('%s  %10d  %s  %d of %d blocks in %d extents' % (
                time.strftime('%m-%d %H:%M:%S', time.gmtime(f['modified'])), f['size'], f['path'], have, f['blocks'],
                len(f['extents'])))


if __name__ == '__main__':
    main()
