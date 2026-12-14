#!/usr/bin/env python3
"""Print the zumapro (Google Tensor G4) block addresses of the Pixel 9a (tegu), from its own device tree.

usage: devices/tegu/soc/zumapro-addrs.py DEVICE-TREE.dtb [> devices/tegu/soc/zumapro.addrs]

NOTES, NOT BOOT-ARGUMENTS. No driver of the kernel reads any of these names. These are the addresses a zumapro
driver will need, read out of the phone's tree so that the head of such a driver can say where its numbers came from.
Made from the Pixel 8's zuma-addrs.py: Google's Android tree for zumapro keeps zuma's compatibles for most blocks
(samsung,zuma-clock, google,zuma-chipid, arm,malit6xx, google,edgetpu-zuma); only the pin controllers say zumapro.

Every address is read with the #address-cells of the node's parent. Reserved-memory regions are looked up under
/reserved-memory only. A name whose node is not in the tree is said so on stderr. Only numbers are read out.
"""
import struct
import sys

FDT_MAGIC = 0xd00dfeed


def nodes_of(blob):
    """Every node of a flattened device tree: {path: {property: bytes}}."""
    magic, _, off_struct, off_strings = struct.unpack('>IIII', blob[:16])
    if magic != FDT_MAGIC:
        sys.exit('zumapro-addrs.py: not a flattened device tree')
    out, path, at = {}, [], off_struct
    while True:
        token = struct.unpack('>I', blob[at:at + 4])[0]
        at += 4
        if token == 1:                                  # FDT_BEGIN_NODE
            end = blob.index(b'\0', at)
            path.append(blob[at:end].decode())
            at = (end + 4) & ~3
            out['/'.join(path) or '/'] = {}
        elif token == 2:                                # FDT_END_NODE
            path.pop()
        elif token == 3:                                # FDT_PROP
            length, name_off = struct.unpack('>II', blob[at:at + 8])
            at += 8
            name = blob[off_strings + name_off:blob.index(b'\0', off_strings + name_off)].decode()
            out['/'.join(path) or '/'][name] = blob[at:at + length]
            at = (at + length + 3) & ~3
        elif token == 4:                                # FDT_NOP
            continue
        elif token == 9:                                # FDT_END
            return out
        else:
            sys.exit(f'zumapro-addrs.py: unexpected token {token}')


def parent(path):
    return path.rsplit('/', 1)[0] or '/'


def address_cells(nodes, path):
    """The #address-cells that applies to `path`'s reg: its parent's (2 when the parent does not say)."""
    value = nodes.get(parent(path), {}).get('#address-cells')
    return struct.unpack('>I', value)[0] if value else 2


def first_address(nodes, path):
    reg = nodes[path].get('reg', b'')
    cells = address_cells(nodes, path)
    if len(reg) < cells * 4:
        return None
    value = 0
    for i in range(cells):
        value = (value << 32) | struct.unpack_from('>I', reg, i * 4)[0]
    return value


def by_compatible(nodes, compatible):
    for path, props in nodes.items():
        if compatible.encode() in props.get('compatible', b'').split(b'\0') and 'reg' in props:
            return path
    return None


def by_name(nodes, leaf, under=None):
    for path in nodes:
        if under is not None and parent(path) != under:
            continue
        if path.rsplit('/', 1)[-1].split('@', 1)[0] == leaf and 'reg' in nodes[path]:
            return path
    return None


# name, how it is found, what
BLOCKS = [
    ('zumapro_chipid',        ('compatible', 'google,zuma-chipid'),      'chip id'),
    ('zumapro_gsa',           ('compatible', 'google,gs101-gsa-v1'),     'GSA (security processor) mailbox'),
    ('zumapro_pinctrl',       ('compatible', 'google,zumapro-pinctrl'),     'first of the 13 pin controllers'),
    ('zumapro_cmu',           ('compatible', 'samsung,zuma-clock'),      'clock management unit'),
    ('zumapro_pmu',           ('compatible', 'samsung,gs101-pmu'),       'power management unit'),
    ('zumapro_gpu',           ('compatible', 'arm,malit6xx'),            'Mali G3D GPU'),
    ('zumapro_tpu',           ('compatible', 'google,edgetpu-zuma'),     'Edge TPU'),
    ('zumapro_decon',         ('name', 'drmdecon'),                      'first display controller (DECON0)'),
    ('zumapro_dsim',          ('name', 'drmdsim'),                       'first DSI host (DSIM0)'),
    ('zumapro_sysmmu_pcie',   ('compatible', 'samsung,pcie-sysmmu'),     'SysMMU of the PCIe block'),
    ('zumapro_gsa_mem',       ('reserved', 'gsa'),                       'reserved memory: GSA'),
    ('zumapro_tpu_fw_mem',    ('reserved', 'tpu_fw'),                    'reserved memory: TPU firmware'),
    ('zumapro_aoc_mem',       ('reserved', 'aoc'),                       'reserved memory: always-on compute'),
    ('zumapro_pkvm_fw_mem',   ('reserved', 'pkvm_guest_firmware'),       'reserved memory: pKVM guest firmware'),
]


def main():
    sys.stdout.reconfigure(newline='\n')        # LF on Windows too
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    nodes = nodes_of(open(sys.argv[1], 'rb').read())
    found = 0
    print(f'# zumapro block addresses, by devices/tegu/soc/zumapro-addrs.py from {sys.argv[1]}: notes, not boot-arguments')
    for name, (how, key), what in BLOCKS:
        if how == 'compatible':
            path = by_compatible(nodes, key)
        elif how == 'name':
            path = by_name(nodes, key)
        else:
            path = by_name(nodes, key, under='/reserved-memory')
        address = first_address(nodes, path) if path else None
        if address is None:
            print(f'zumapro-addrs.py: {name}: no node in the tree ({how} {key})', file=sys.stderr)
            continue
        print(f'{name}={address:#x}\t# {what}: {path}')
        found += 1
    if not found:
        sys.exit('zumapro-addrs.py: found none of the expected nodes; is this the Pixel 8\'s own device tree?')


if __name__ == '__main__':
    main()
