#!/bin/bash
# devices/tegu/fetch-ipsw.sh: the iOS this port runs -- iOS 27.2 (24B119) for the iPhone 11 (iPhone12,1, n104ap, A13,
# arm64e) -- from Apple's own CDN, checked against the size and SHA-256 ipsw.me lists for it (2026-12-15). Then it puts
# devices/tegu/sysimage/ios27.2-n104ap.patch into the kernel tree's sysimage/unpack.sh (which knows an IPSW by its size)
# and says what to run next. The IPSW is yours to download: nothing of Apple's is in this repository.
#
#   devices/tegu/fetch-ipsw.sh [DIR]          -> DIR/iPhone12,1_27.2_24B119_Restore.ipsw (default ~/ipsw), 10.98 GB
set -e -o pipefail
here=$(cd "$(dirname "$0")" && pwd)
tree=$(cd "$here/../.." && pwd)
dir=${1:-$HOME/ipsw}
name=iPhone12,1_27.2_24B119_Restore.ipsw
url=https://updates.cdn-apple.com/2026FallFCS/22a2de9b-5ef9-44b7-9ace-62f861167fd8/$name
size=10977446442
sha256=35cb92a648aa7ed8fa1c609f4f900bc6e51e339f4b7c2e3b66ecc39f5f23906a
mkdir -p "$dir"
f=$dir/$name
if [ "$(stat -c %s "$f" 2>/dev/null || echo 0)" != "$size" ]; then
	echo "fetch-ipsw.sh: downloading $name (10.98 GB) into $dir"
	curl -fL -C - -o "$f" "$url"
fi
[ "$(stat -c %s "$f")" = "$size" ] || { echo "fetch-ipsw.sh: $f is not $size bytes" >&2; exit 1; }
echo "fetch-ipsw.sh: checking its SHA-256"
echo "$sha256  $f" | sha256sum -c - >/dev/null || { echo "fetch-ipsw.sh: $f: SHA-256 differs from Apple's ($sha256)" >&2; exit 1; }
echo "fetch-ipsw.sh: $f: Apple's 27.2 24B119 for iPhone12,1, checked"

if [ -f "$tree/sysimage/unpack.sh" ] && ! grep -q 24B119 "$tree/sysimage/unpack.sh"; then
	(cd "$tree" && patch -p1 --forward -s < "$here/sysimage/ios27.2-n104ap.patch") &&
		echo "fetch-ipsw.sh: sysimage/unpack.sh now knows 27.2 24B119 n104ap (devices/tegu/sysimage/ios27.2-n104ap.patch)"
fi
cat <<EOF

Next, in the kernel tree (INSTALL-PLAN.md, phase 4):
  sysimage/unpack.sh $f        # Apple's root volume and cryptexes out of it (aea-decrypt.py for the .aea ones)
  xnuloader/mkidentity.sh $f   # the loader carries the iPhone 11's identity (n104ap) for launchd
EOF
