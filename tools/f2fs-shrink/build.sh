#!/bin/sh
# f2fs-shrink for the phone: a static aarch64 Linux program, no C library (clang and ld.lld)
cd "$(dirname "$0")" && clang --target=aarch64-linux-gnu -O2 -ffreestanding -fno-stack-protector -nostdlib -static \
	-fuse-ld=lld -Wl,-e,_start -o f2fs-shrink f2fs-shrink.c && echo "built $(pwd)/f2fs-shrink"
