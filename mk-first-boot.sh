#!/bin/bash
# The Pixel 9a's first HakiOS boot (docs/porting/index.md, step 2): one boot image for `fastboot boot`, nothing flashed.
#
#   devices/tegu/mk-first-boot.sh            -> build/tegu/hakios-tegu.img
#
# In it: HakiOS's U-Boot for tegu (devices/tegu/u-boot), and in the ramdisk the HakiOS loader with a payload of the
# kernel as built (make kernel) and the Apple-free `hello` (prebuilt/userland/hello) as user space, with this
# configuration's boot-arguments (configs/tegu.config: no storage), or FIRST_ARGS.
#
# The loader is built with devices/tegu/xnuloader/zumapro.patch applied (platform tegu: eight cores), when it applies;
# without it the loader takes the phone for zuma (platform akita) and cpus= is capped at 8 here.
#
# What to expect on the phone, in order, all on the screen (there is no USB under U-Boot yet):
#   U-Boot's banner; "[oosexgang] hakios: the container is N bytes into the ramdisk", "payload of ...", "loader of ...";
#   the loader's "== XNULOADER v3 ==", "CNTFRQ=...", "platform tegu" ("platform akita" without the loader patch); the kernel's lines; "Hello from user space on
#   Darwin!"; then the phone restarts by itself (into Android). A step that is not reached is the one to look at
#   (devices/tegu/README.md, "First boot").
#
# Needs: make kernel (hakios-kernel; prebuilt/hakios-kernel copied there will do for this first run); an AArch64 GCC for
# U-Boot (CROSS_COMPILE=...; LLVM's linker does not link a working U-Boot); clang and lld-link for the loader; uefi/
# (oosexgang/hakios-uefi) at its main with the commit of its pull request 2 (hakios load finds the container behind
# U-Boot): git -C uefi am devices/tegu/u-boot/hakios-uefi-load-behind-kernel.patch. U-Boot is made from this device's
# board profile (uefi-profiles/google/tegu) by uefi/u-boot/apply.sh; devices/tegu/u-boot/zuma.patch is put in by this
# script (below: the layout before main's profiles, pull request 2's own branch, still builds too).
set -e
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/../.."
out=build/tegu
mkdir -p "$out"

[ -f hakios-kernel ] || { echo "mk-first-boot.sh: no hakios-kernel: make kernel first" >&2; exit 1; }
[ -f xnuloader/identity.h ] || PLACEHOLDER=1 xnuloader/mkidentity.sh
# the loader's platform for the Tensor G4 (devices/tegu/xnuloader/zumapro.patch), once
if ! grep -q platform_tegu xnuloader/loader.c; then
	if patch -p1 --forward --dry-run -s < "$here/xnuloader/zumapro.patch" >/dev/null 2>&1; then
		patch -p1 --forward -s < "$here/xnuloader/zumapro.patch" && echo "mk-first-boot.sh: loader: platform tegu added (xnuloader/zumapro.patch)"
	else
		echo "mk-first-boot.sh: loader: xnuloader/zumapro.patch does not apply; the loader will say platform akita (cpus capped at 8)" >&2
	fi
fi
xnuloader/build.sh >/dev/null
python3 tools/hakios-config.py check >/dev/null

# the configuration's arguments, or FIRST_ARGS=... instead (FIRST_ARGS="cpus=1": one core, as the 8a's first run)
# hello built from source (make hello: hello_wait= and the drivers' sysctls) when there is one, else the prebuilt one
# (userland/hello.arm64 first: userland/build.sh rebuilds userland/hello for the unpacked user space -- arm64e for 16.6.1
# d16ap -- and the kernel refuses that static program as process 1 even with hakios_arm64e=1, EBADARCH, 2026-11-23;
# make hello builds it arm64: cp userland/hello userland/hello.arm64 after it)
hello=userland/hello.arm64; [ -f "$hello" ] || hello=userland/hello; [ -f "$hello" ] || hello=prebuilt/userland/hello
echo "mk-first-boot.sh: user space: $hello"
# FW_IMAGE=userland/root.apfs: the small image carried too, as the second RAM disk (md1), hello staying the root (md0,
# the loader's resident image): the drivers read the phone's firmware from its fw/ without a root mounted
# (drivers/storage/hakios.image.c, hakios_image_file) -- haptic=3, amp=3, aoc=3, the Mali
# FLASH_ROOT=1: iOS from the phone's flash (INSTALL-PLAN.md, phase 4): the boot volume (userland/flashboot.apfs, md0,
# resident) and the small image (userland/root.apfs, md1), both made by
#   NO_SYSTEM=1 CRYPTEXES=flash FLASHBOOT=1 REST=1 userland/build.sh
# and the kernel's built-in root_apfs=ufs_darwin: init mounts Apple's root volume from darwin (ufs=2 among the
# arguments), the two cryptexes behind it. Without ufs_write=1 nothing is written: /private/var is in memory.
if [ -n "${FLASH_ROOT:-}" ]; then
	[ -f userland/flashboot.apfs ] || { echo "mk-first-boot.sh: no userland/flashboot.apfs (FLASHBOOT=1 userland/build.sh)" >&2; exit 1; }
	# Darwin's launchd asks for the iPhone it runs on ("failed to query hardware target: 22" with the placeholder,
	# 2026-11-23): the loader has to carry that iPhone's identity, xnuloader/mkidentity.sh (from sysimage's device tree)
	if grep -q hakios-placeholder xnuloader/identity.h; then
		echo "mk-first-boot.sh: xnuloader/identity.h is the placeholder: run xnuloader/mkidentity.sh first" >&2; exit 1
	fi
	disks="resident=userland/flashboot.apfs ramdisk=userland/root.apfs"
	echo "mk-first-boot.sh: flash root: flashboot.apfs $(( $(stat -c %s userland/flashboot.apfs) / 1048576 )) MB (md0), root.apfs $(( $(stat -c %s userland/root.apfs) / 1048576 )) MB (md1)"
elif [ -n "${FW_IMAGE:-}" ]; then
	disks="resident=$hello ramdisk=$FW_IMAGE"
	echo "mk-first-boot.sh: firmware image: $FW_IMAGE ($(( $(stat -c %s "$FW_IMAGE") / 1048576 )) MB, md1)"
else
	disks="ramdisk=$hello"
fi
args=${FIRST_ARGS-$(python3 tools/hakios-config.py args)}
# the Tensor G4 has eight cores: never offer a ninth (the akita platform's default is nine)
case " $args " in *" cpus="*) args=$(echo "$args" | sed -E 's/(^| )cpus=(9|1[0-9])( |$)/\1cpus=8\3/');; *) args="$args cpus=8";; esac
# hakios_arm64e=1: the kernel execs arm64e programs only with it, and userland/build.sh builds hello for the unpacked user
# space's architecture (arm64e for 16.6.1 d16ap); harmless for an arm64 one (the 8a's bootrun.sh always gives it)
case "$args" in *hakios_arm64e=*) ;; *) args="$args hakios_arm64e=1";; esac
echo "mk-first-boot.sh: kernel $(strings hakios-kernel | grep -m1 'Darwin Kernel Version' | cut -c1-90)"
# QUIET=1: no -v -- the kernel's log is not shown on the screen (iOS's Apple logo, then its own screens); it is still in
# the kernel's buffer, which devices/tegu/tools/usbmux-log.py -k reads over the cable while iOS runs
verbose=-v; [ -n "${QUIET:-}" ] && verbose=
echo "mk-first-boot.sh: arguments: ${verbose:+$verbose }$args"
xnuloader/mkpayload.py -o "$out/payload.bin" kernel=hakios-kernel $disks --cmdline "${verbose:+$verbose }$args"

# U-Boot, in either of hakios-uefi's two layouts:
#   - its main from 2026-11-21: board profiles. u-boot/apply.sh google/tegu takes this device's profile
#     (uefi-profiles/google/tegu, HAKIOS_PROFILE_ROOT), and U-Boot's source is build/u-boot-tegu-src: cloned once at
#     hakios-uefi's pin, from the u-boot/ of the earlier layout when there is one (no download then). Built here with
#     what its build.sh runs, not build.sh itself: that copies the board's files again, and UBOOT_ENV's lines with them.
#   - before that: u-boot/ made once by apply.sh, this device's files copied in, built by build.sh tegu.
if grep -q 'PROFILE=' uefi/u-boot/apply.sh; then
	ubsrc=$PWD/build/u-boot-tegu-src
	ubout=$PWD/build/u-boot-tegu
	if [ ! -d "$ubsrc/.git" ] && [ -d u-boot/.git ] && [ "$(git -C u-boot rev-parse HEAD)" = "$(cat uefi/u-boot/BASE_COMMIT)" ]; then
		git clone -q u-boot "$ubsrc"
	fi
	HAKIOS_PROFILE_ROOT="$here/uefi-profiles" U_BOOT="$ubsrc" uefi/u-boot/apply.sh google/tegu
else
	ubsrc=$PWD/u-boot
	ubout=$ubsrc/build-tegu
	[ -d u-boot ] || uefi/u-boot/apply.sh
	cp -r "$here/u-boot/files/." u-boot/          # this device's U-Boot files, as apply.sh does at the start
	cp uefi/u-boot/files/cmd/hakios.c u-boot/cmd/hakios.c
fi
# UBOOT_ENV="name=value" lines (one per line) added to the environment for one experiment, after the device's own (the
# later of two settings is the one U-Boot keeps); OUT=name.img for the image's name
if [ -n "${UBOOT_ENV:-}" ]; then
	printf '\n/* added by mk-first-boot.sh for this build (UBOOT_ENV) */\n%s\n' "$UBOOT_ENV" \
		>> "$ubsrc/board/samsung/exynos-mobile/hakios-tegu.env"
	echo "mk-first-boot.sh: U-Boot environment added:"; echo "$UBOOT_ENV" | sed 's/^/  /'
fi
# the zuma pieces in the generic Exynos phone board (hakios_zuma.c built, U-Boot's load address noted): once
# (the board's own files back to upstream's first, so that the patch as it is now goes onto them, whatever was applied before)
git -C "$ubsrc" checkout -q -- board/samsung/exynos-mobile/exynos-mobile.c board/samsung/exynos-mobile/Makefile \
	board/samsung/exynos-mobile/Kconfig
git -C "$ubsrc" apply "$here/u-boot/zuma.patch" || { echo "mk-first-boot.sh: devices/tegu/u-boot/zuma.patch does not apply" >&2; exit 1; }
grep -q hk_load_base "$ubsrc/cmd/hakios.c" ||
	{ echo "mk-first-boot.sh: uefi/ has no hakios load for a container behind U-Boot (oosexgang/hakios-uefi pull request 2)" >&2; exit 1; }
if [ "$ubsrc" = "$PWD/u-boot" ]; then
	uefi/u-boot/build.sh tegu
else
	if [ -z "${CROSS_COMPILE:-}" ]; then
		for c in aarch64-elf- aarch64-linux-gnu- aarch64-none-elf-; do
			command -v "${c}gcc" >/dev/null && { CROSS_COMPILE=$c; break; }
		done
		[ -n "${CROSS_COMPILE:-}" ] || { echo "mk-first-boot.sh: no AArch64 GCC on PATH (CROSS_COMPILE=...)" >&2; exit 1; }
	fi
	make -C "$ubsrc" -s O="$ubout" CROSS_COMPILE="$CROSS_COMPILE" hakios_tegu_defconfig
	make -C "$ubsrc" -s O="$ubout" CROSS_COMPILE="$CROSS_COMPILE" -j"$(nproc)"
	[ "$(dd if="$ubout/u-boot.bin" bs=1 count=4 skip=56 2>/dev/null)" = ARMd ] ||
		{ echo "mk-first-boot.sh: $ubout/u-boot.bin has no AArch64 image header" >&2; exit 1; }
	ls -la "$ubout/u-boot.bin"
fi

# mkubootimg.py wants the phone's own tree there (a Pixel's image does not carry it: the bootloader hands over its own);
# pull-boot-info.sh leaves it in boot-info/ (kept out of git: it carries the phone's identifiers)
if [ ! -f "$here/prebuilt/device-tree.dtb" ]; then
	[ -f "$here/boot-info/fdt.dtb" ] || { echo "mk-first-boot.sh: no boot-info/fdt.dtb: run devices/tegu/pull-boot-info.sh first" >&2; exit 1; }
	cp "$here/boot-info/fdt.dtb" "$here/prebuilt/device-tree.dtb"
fi
python3 tools/mkubootimg.py -d tegu -u "$ubout/u-boot.bin" -p "$out/payload.bin" -o "$out/${OUT:-hakios-tegu.img}"
echo
echo "mk-first-boot.sh: $out/${OUT:-hakios-tegu.img}. On a machine where fastboot reaches the phone (Windows' platform-tools):"
echo "  adb reboot bootloader"
echo "  fastboot boot $out/${OUT:-hakios-tegu.img}"
echo "Nothing is flashed: a restart gives the phone back to Android."
