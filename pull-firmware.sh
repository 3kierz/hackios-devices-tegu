#!/bin/bash
# devices/tegu/pull-firmware.sh (make firmware DEVICE=tegu): the Pixel 9a's firmware off its own Android, into the
# folders userland/build.sh packs into the image's fw/ -- never into git (the vendor's files: tools/provenance-check.py).
# What /vendor/firmware holds on a Pixel 9a (listed 2026-12-15, Android 17 CP4A.261205.008.B2):
#
#   ../fw-gpu      mali_csffw-*.bin                    the Mali-G715's CSF firmware (drivers/gpu: fw/mali_csffw-r54p2.bin)
#   ../fw-haptic   cs40l26*.wmfw, cs40l26*.bin          Cirrus's RAM firmware and tunings for the CS40L26A
#   ../fw-audio    ti_sp_tuning.bin,                    the two TI TAS2572 amplifiers' tunings (no driver yet; the
#                  tismartpa_driver_tuning.bin          Pixel 8's were CS35L41 files)
#   ../fw-aoc      aoc.bin                              the AoC's signed image (29 MB: audio, sensors; aoc=3)
#   ../fw-wifi     *_4383_a3 bcmdhd files, fw_bcmdhd.*, the BCM4383 rev a3's firmware, map, calibration, CLM and tx
#                  bcmdhd.cal_*, brcm/*.hcd             caps (the Pixel 8a's chip), and the Bluetooth patches
#   ../fw-touch    synaptics*.img                       the Synaptics touch controller's firmware (for a driver to come)
#
# Needs the phone on adb with root (Magisk, KernelSU). Only reads: /vendor/firmware is copied to a staging folder by su
# and pulled. A file missing on another Android build is said, not fatal.
set -e -o pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$here/../.."
command -v adb >/dev/null || PATH=$HOME/bin:$PATH
S=/data/local/tmp/hakios-fw
adb get-state >/dev/null

adb shell "su -c 'sh -c \"
rm -rf $S; mkdir -p $S/gpu $S/haptic $S/audio $S/aoc $S/wifi $S/touch
cd /vendor/firmware
for f in mali_csffw-*.bin; do cp \\\$f $S/gpu/; done
for f in cs40l26*.wmfw cs40l26*.bin; do cp \\\$f $S/haptic/; done
for f in ti_sp_tuning.bin tismartpa_driver_tuning.bin; do cp \\\$f $S/audio/ || echo missing \\\$f; done
cp aoc.bin $S/aoc/
for f in fw_bcmdhd.bin fw_bcmdhd.map fw_bcmdhd.bin_4383_a3 fw_bcmdhd.map_4383_a3 bcmdhd.cal_* bcmdhd_clm.blob_4383_a3 bcmdhd_txcap.blob_4383_a3 brcm/*.hcd; do cp \\\$f $S/wifi/ || echo missing \\\$f; done
for f in synaptics*.img; do cp \\\$f $S/touch/; done
chmod -R a+rX $S\"'" || { echo "pull-firmware.sh: su did not answer (root is needed to read /vendor/firmware)" >&2; exit 1; }
for d in gpu haptic audio aoc wifi touch; do
	mkdir -p fw-$d
	adb pull "$S/$d/." "fw-$d/" >/dev/null
	echo "pull-firmware.sh: fw-$d: $(ls fw-$d | wc -l) files, $(du -sh fw-$d | cut -f1)"
done
adb shell "su -c 'rm -rf $S'" >/dev/null 2>&1 || true
echo "pull-firmware.sh: done; userland/build.sh packs what each driver reads into the image's fw/"
