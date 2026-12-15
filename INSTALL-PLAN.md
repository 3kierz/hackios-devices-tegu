# Full iOS 27.2 on the Pixel 9a: the install plan (for review, nothing done yet)

Written 2026-12-15. **Nothing in this document has been done to the phone.** Each phase ends at a point where you
decide whether to go on. It follows the Pixel 8's plan, which was carried out to the end (iOS booting from the Pixel 8's
own flash: [3kierz/hackios-devices-shiba INSTALL-PLAN.md](https://github.com/3kierz/hackios-devices-shiba/blob/main/INSTALL-PLAN.md),
whose 34 boots record every problem met between Apple's launchd and the home screen).

## What changes, in one paragraph

iOS's system is too big for `fastboot boot` (about 10 GB against a 64 MB boot image), so it lives on the phone's own
storage, in a partition of its own (`darwin`) cut from the end of Android's `userdata`. **Cutting it erases everything
in Android's data partition.** Android itself (system, vendor, the bootloader, both slots) is not touched, and the phone
keeps booting Android exactly as now; HakiOS starts only when you `fastboot boot` its image from the computer.

## The facts this rests on (read from your phone, 2026-12-15)

| | |
|---|---|
| Storage | UFS, Samsung KLUDG4UHGC-B0E1; LUN 0 is `sda`: 31,147,008 blocks of 4096 (128 GB) |
| `userdata` | `sda34`, **the last partition of LUN 0**: LBA 2449894..31147002 (109.5 GiB) |
| Your data in it | **80 GB used of 109 GB** |
| Identity/radio partitions | `persist`, `efs`, `efs_backup`, `modem_userdata`, `trusty_persist`, `trusty_userdata`, `mfg_data`, `fips`, `ufs_internal`: never written |
| Boot chain | Google's bootloader on LUNs 1-3 (`sdb`, `sdc`, `sdd`): never written |
| The iOS | **27.2 (24B119), iPhone12,1 (n104ap)**: root volume `141-08279-215.dmg.aea` (7.99 GB), OS cryptex `141-10128-227.dmg.aea` (2.42 GB), App cryptex `141-08824-244.dmg` (17 MB); `DeviceTree.n104ap.im4p` (from the IPSW's BuildManifest) |

## What is different from the Pixel 8's run

| | Pixel 8 | Pixel 9a |
|---|---|---|
| iOS | 16.6.1 d16ap, then 27.2.1 d16ap (iPhone 13 mini) | **27.2 n104ap (iPhone 11)** -- also arm64e (A13), the same iOS generation as the kernel's `akita-port` branch |
| Identity | `mkidentity.sh` from d16ap's tree | from `DeviceTree.n104ap.im4p`: model iPhone12,1, N104AP |
| Screen iOS draws | 1080 x 2340 (13 mini) | **828 x 1792 at @2x** (the iPhone 11's own), scaled to the panel's 1080 x 2424; `fbwidth=828 fbheight=1792 fbscale=2` to try, or full screen scaled |
| CoreAnimation's metallib | the iPhone 11's (16.5) from `~/ca-share` | the iPhone 11's own, from this very IPSW's QuartzCore (`tools/ca-metallib.py CA_QC_METALLIB=`) |
| Root + cryptexes on darwin | ends at block 3881984 for 27.2.1 d16ap | to be measured once unpacked (the IPSW's images are 8 + 2.4 GB encrypted); it must end below the kernel's write floor (`UFS_WRITE_FIRST`, 4194304 = 16 GiB), or that floor moves |
| U-Boot's UFS | brought up and read (Pixel 8, runs 7-9) | **zuma's bring-up on zumapro, not yet run**: phase 1 |
| Touch | the Goodix driver | **none yet** (Synaptics): iOS will run without touch until it is written; USB (usbmux) and the keys are the way in |

## Phase 0: back up (you, then the tools; nothing written to the phone)

1. **Your own data** (80 GB). After phase 3 it is gone from the phone.
2. **The partitions that cannot be made again** and the tables: `devices/tegu/tools/backup.py OUTDIR --with-bootchain`
   (read only; 56 partitions and the four LUNs' tables, about 3.8 GB, never in git). Its plan was checked against this
   phone's partition names (all 56 present) and LUN 0's real table (`tests/install-tools-test.py`, 2026-12-15).
3. **A way back that does not need Android:** Google's factory image for your build (CP4A.261205.008.B2) and
   `flash-all`, which writes LUN 0's table from the bootloader image's own layout. To be checked before phase 3, as for
   the Pixel 8.

## Phase 1: UFS in U-Boot, read only (no risk to the phone)

The Pixel 8's U-Boot brings the storage up from cold (`hakios_zuma_ufs.c` with Samsung's zuma CAL). zumapro has the
same controller, PHY, pins and PMU/sysreg offsets in its tree; its CAL values may differ.

1. `UBOOT_ENV="hakios_ufs=1" FIRST_ARGS="cpus=1" mk-first-boot.sh`, `fastboot boot`: does `scsi scan` see four LUNs, and
   `part list` LUN 0's 34 partitions?
2. If the link does not come up: zumapro's CAL out of this phone's `vendor_kernel_boot` (`ufs-exynos-gs.ko`), as was
   done for zuma, into `zuma-cal/` under a zumapro switch.
3. The same blocks read in U-Boot and in Android, hashes compared (LUN 0's first 8 and last blocks).

## Phase 2: the tools (done on the computer, 2026-12-15)

`tools/tegu_install.py` holds this phone's facts; `backup.py`, `carve.py` and `darwin-write.py` are the Pixel 8's with
them. `tests/install-tools-test.py` on LUN 0's real first 8 blocks: **all passed** -- 32 GiB gives userdata
LBA 2449894..22757887 (77.47 GiB) and darwin sda35 LBA 22757888..31147002 (32.00 GiB), entries 34-35 the only ones changed.

## Phase 3: the partition (the one destructive step, your decision)

**Done on 2026-12-15 without erasing anything** (the steps below are the wiping way, kept for another phone): Android's
own kernel shrank the f2fs on userdata online (`tools/f2fs-shrink/`, built with `build.sh`; the 9a's userdata is
metadata-encrypted, so the f2fs is read through its dm device), then `tools/carve.py --keep-data BACKUPDIR 32` (with
the kernel tree's `tools/userdata-carve.py` patched by `tools/userdata-carve-shrunk.patch`) made the table for the
shrunk filesystem, and its three `dd` commands wrote it in the same Android session -- before any restart, since
fs_mgr grows userdata's f2fs to its partition at every boot. Before shrinking, the tail's data has to fit in the free
segments below the new end (here 21.6 GiB into 35 GiB): a backup kept on the phone itself (22 GB) had to go first.
Result: userdata 2449894..22758394, darwin sda35 22758400..31147002; `BACKUPDIR/carve/darwin.json` holds them.

1. **Size**: 32 GiB (Apple's volumes below 16 GiB, the data volume from 16 GiB on). About 77 GiB left for Android,
   which matters if you mean to put your 80 GB back.
2. The new GPT written from Android's root shell with `dd` (head and tail of LUN 0), read back, compared -- the three
   commands carve.py prints.
3. `fastboot -w`: Android makes `userdata` again at its new size. **This is where your data goes.**

## Phase 4: iOS on the partition

1. `devices/tegu/fetch-ipsw.sh`: the IPSW from Apple (SHA-256 checked) and `sysimage/unpack.sh` taught 24B119.
2. `sysimage/unpack.sh IPSW`, `xnuloader/mkidentity.sh IPSW`; the user space as the Pixel 8 built it:
   `XNU_PTRAUTH_INTRINSICS=1 STOCK_DENY="com.apple.watchdogd com.apple.imagent com.apple.accessibility.axassetsd com.apple.wifip2pd com.apple.fairplayd.H2 com.apple.security.cryptexd" LOCKDOWND=1 BLUETOOTH=1 STATIC_ARCH=arm64
   NO_SYSTEM=1 CRYPTEXES=flash FLASHBOOT=1 REST=1 userland/build.sh` (theos's bin at the end of PATH). imagent left out:
   with no Apple ID or SIM it spins in a Swift task at ~40% of the one core, with the kernel at ~44% beside it, and the
   boot's migration bar crawls (2026-12-15); axassetsd the same; wifip2pd (no supported Wi-Fi), fairplayd.H2 (KeepAlive,
   exit 1) and cryptexd (SIGTRAP before its init marker) were relaunched 14-73 times in 10 minutes, launchd at 36%. siriactionsd
   stays in, though its BackgroundShortcutRunner spins at ~30%: left out, SpringBoard aborted three times
   (an Objective-C exception) within 4 minutes and iOS rebooted itself towards recovery.
3. The root volume and both cryptexes back to back into `darwin` (`fastboot flash darwin` in sparse pieces, as the
   Pixel 8; read back from Android and compared), `protected_blocks` set.
4. `FLASH_ROOT=1 FIRST_ARGS="cpus=4 ufs=2 ignition_force_dylib_root=cryptex launchd_unsecure_cache=1 return_panic=1
   loader_return_after=60 usbmux=1" devices/tegu/mk-first-boot.sh`, `fastboot boot`. What the first runs (2026-12-15) taught:
   - **cpus=4**: the four A520s. The A720s and the X4 (cpus 4-7) are accepted by the firmware's PSCI CPU_ON and never
     come up ("has not joined: no sign of it since the firmware took the request"); XNU then waits on them until the
     watchdog. Not understood yet.
   - **no `buttons=1`**: that is the POCO's Qualcomm key driver (it maps the Snapdragon PMIC arbiter at 0xc440000 and
     the kernel takes a data abort). The zuma keys are CONFIG_HAKIOS_AKITA_KEYS, built in, no argument.
   - **no `bldrlog=`**: this kernel has no such argument.
   - **the kernel's log in Android**: `return_panic=1 loader_return_after=N` hand the log back to the loader on a panic
     or after N seconds; the loader prints it into the bootloader's RAM log and resets by the watchdog
     (xnuloader/zumapro.patch: a reset through the firmware clears that buffer, a watchdog reset keeps it), and
     `pull-log.sh` reads it from /sys/fs/pstore/console-ramoops-0 at the next Android start.
   - **the user space compiled, not prebuilt**: prebuilt/userland is October's (its stage0 mounts /hakios and runs
     /redwood/sbin/init), and `build.sh` falls back to it when there is no `ld64`. theos's Linux toolchain has one:
     `ln -s ~/theos/toolchain/linux/iphone/bin/ld xnu-deps/host/bin/ld64` (what xnu-deps/setup.sh makes), and
     `xnu-deps/host/bin` in PATH.

## Risks, and what limits each

| Risk | Limited by |
|---|---|
| Losing your data | Phase 0.1; it is lost by design in phase 3 |
| A broken partition table | Backups of LUN 0's first and last blocks; the carve checked on the computer first (done); only two GPT entries change |
| Writing the wrong place | `darwin-write.py`'s refusals: the partition's number, name, GUIDs, place and size all checked at write time; U-Boot never writes |
| The phone not booting Android | Android's slots, bootloader and system partitions are never written |
| Identity (IMEI, calibration) | Those partitions are never written, and are backed up in phase 0.2 |
| No touch in iOS | USB and the keys; a Synaptics driver before daily use |
