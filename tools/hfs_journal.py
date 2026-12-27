#!/usr/bin/env python3
"""
tools/hfs_journal.py: the journal of an HFS+ volume replayed, as the kernel does when it mounts the volume.

iOS's data volume (/private/var) is journaled HFS+. When the phone is reset rather than shut down, the newest metadata
-- the catalog's file sizes and extents, the allocation bitmap -- is only in the journal: read without it, the volume
shows a file that grew during the boot as it was at the last checkpoint (each boot-N.log was 0 bytes, 2026-12-20), and
the blocks given to it since are free in the bitmap. tools/pull_ios_data.py replays the journal over what it reads.

The format is Apple's TN1150, "Journal": the journal info block (big-endian, as all of HFS+) gives the journal's place;
the journal header and the block lists are in the byte order of the machine that wrote them (little-endian on the
phone). The journal is a circular buffer after its header sector; each transaction is one or more block lists: a
header of blhdr_size bytes -- max_blocks, num_blocks, bytes_used, checksum, flags, then num_blocks block_info entries
(bnum 8 bytes, bsize 4, checksum or sequence 4), the first of which only links the lists -- followed by the blocks'
data. bnum is in units of the header's size (jhdr_size, the device's sector).

  tools/hfs_journal.py IMAGE      replays IMAGE's journal into IMAGE (an image of the whole volume), and says what it did
"""
import struct
import sys

JOURNAL_MAGIC = 0x4a4e4c78     # 'JNLx'
ENDIAN_MAGIC = 0x12345678
VOLUME_JOURNALED = 1 << 13     # kHFSVolumeJournaledBit
JIB_IN_FS = 0x1                # kJIJournalInFSMask
JIB_OTHER_DEVICE = 0x2         # kJIJournalOnOtherDeviceMask
BLHDR_CHECKSUM_SIZE = 32
JHDR_CHECKSUM_SIZE = 44


def checksum(data):
    """the journal's checksum (hfs_journal.c, calc_checksum)"""
    c = 0
    for x in data:
        c = ((c << 8) ^ (c + x)) & 0xffffffff
    return ~c & 0xffffffff


def journal_location(volume_header, read_block):
    """(byte offset, size) of the volume's journal, or None: volume_header is the 512 bytes at offset 1024"""
    attributes, jib_block = struct.unpack('>I4xI', volume_header[4:16])
    if not attributes & VOLUME_JOURNALED or jib_block == 0:
        return None
    jib = read_block(jib_block)
    flags, = struct.unpack('>I', jib[:4])
    offset, size = struct.unpack('>QQ', jib[36:52])
    if not flags & JIB_IN_FS or flags & JIB_OTHER_DEVICE:
        return None
    return offset, size


def replay(journal):
    """
    The writes the journal holds, oldest first: a list of (byte offset on the volume, data), and a description.
    The transactions from the header's start to its end, then -- as the kernel does -- any after the end whose block
    lists are whole (their checksums right) and whose sequence numbers go on from the last one replayed: the header is
    written after its transactions, so a reset can leave the newest ones past its end.
    """
    e = '<' if struct.unpack('<I', journal[4:8])[0] == ENDIAN_MAGIC else '>'
    magic, endian, start, end, size, blhdr_size, jhdr_checksum, jhdr_size = struct.unpack(e + 'IIQQQIII', journal[:44])
    if magic != JOURNAL_MAGIC or endian != ENDIAN_MAGIC:
        raise ValueError('no journal header (magic %#x)' % magic)
    header = bytearray(journal[:JHDR_CHECKSUM_SIZE])
    header[36:40] = b'\0\0\0\0'
    if checksum(header) != jhdr_checksum:
        raise ValueError('the journal header\'s checksum is wrong')
    if size > len(journal) or blhdr_size < 16 + 16 or jhdr_size == 0:
        raise ValueError('a journal header that does not fit (size %d, blhdr_size %d)' % (size, blhdr_size))

    def wrap(off):
        return jhdr_size + (off - size) if off >= size else off

    def read(off, n):
        parts = []
        while n:
            off = wrap(off)
            k = min(n, size - off)
            parts.append(journal[off:off + k])
            off += k
            n -= k
        return b''.join(parts), wrap(off)

    def block_list(off):
        """the block list at off: (its writes, bytes_used, sequence number) or None if it is not a whole one"""
        head, _ = read(off, blhdr_size)
        max_blocks, num_blocks, bytes_used, list_checksum, flags = struct.unpack(e + 'HHIIi', head[:16])
        check = bytearray(head[:BLHDR_CHECKSUM_SIZE])
        check[8:12] = b'\0\0\0\0'
        if checksum(check) != list_checksum or num_blocks == 0 or 16 + 16 * num_blocks > blhdr_size:
            return None
        if bytes_used < blhdr_size or bytes_used > size - jhdr_size:
            return None
        sequence, = struct.unpack(e + 'I', head[16 + 12:16 + 16])
        writes = []
        data_off = wrap(off + blhdr_size)
        total = blhdr_size
        for i in range(1, num_blocks):
            bnum, bsize, _ = struct.unpack(e + 'qiI', head[16 + 16 * i:32 + 16 * i])
            if bsize <= 0 or total + bsize > bytes_used:
                return None
            data, data_off = read(data_off, bsize)
            total += bsize
            if bnum != -1:              # (-1: a block given back in the same transaction, "killed")
                writes.append((bnum * jhdr_size, data))
        return writes, bytes_used, sequence

    writes, lists, past_end = [], 0, 0
    off, last_sequence = start, None
    while off != end:
        got = block_list(off)
        if got is None:
            raise ValueError('a damaged block list at %d, before the journal\'s end' % off)
        writes += got[0]
        last_sequence = got[2]
        off = wrap(off + got[1])
        lists += 1
    # past the end: whole block lists of the same transaction or the next one
    while last_sequence is not None and past_end < 4096:
        got = block_list(off)
        if got is None or got[2] not in (last_sequence, (last_sequence + 1) & 0xffffffff) or not got[0]:
            break
        writes += got[0]
        last_sequence = got[2]
        off = wrap(off + got[1])
        past_end += 1
    said = '%d block lists from %d to %d, %d after the end; %d writes, %d KB' % (
        lists, start, end, past_end, len(writes), sum(len(d) for _, d in writes) >> 10)
    return writes, said


def blocks(writes, block_size, base_block):
    """the writes as whole blocks: {block number: its newest data}; base_block(n) gives a block a partial write lands in"""
    out = {}
    for offset, data in writes:
        pos = 0
        while pos < len(data):
            b, inner = divmod(offset + pos, block_size)
            k = min(len(data) - pos, block_size - inner)
            if inner == 0 and k == block_size:
                out[b] = bytes(data[pos:pos + k])
            else:
                current = bytearray(out.get(b) or base_block(b))
                current[inner:inner + k] = data[pos:pos + k]
                out[b] = bytes(current)
            pos += k
    return out


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__.strip().splitlines()[-1].strip())
    with open(sys.argv[1], 'r+b') as f:
        def read_block(n, bs=4096):
            f.seek(n * bs)
            return f.read(bs)
        vh = read_block(0)[1024:1536]
        where = journal_location(vh, read_block)
        if where is None:
            print('hfs_journal: the volume has no journal of its own')
            return
        f.seek(where[0])
        writes, said = replay(f.read(where[1]))
        bs, = struct.unpack('>I', vh[40:44])
        replayed = blocks(writes, bs, lambda n: read_block(n, bs))
        for n, data in replayed.items():
            f.seek(n * bs)
            f.write(data)
        print('hfs_journal: %s: %d blocks written' % (said, len(replayed)))


if __name__ == '__main__':
    main()
