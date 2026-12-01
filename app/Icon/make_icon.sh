#!/bin/bash
# Regenerate app/Resources/AppIcon.icns from make_icon.swift.
# Only needed when the design changes; build.sh just copies the committed .icns.
set -euo pipefail
cd "$(dirname "$0")"
WORK="${TMPDIR:-/tmp}/LogikFirestorm-icon"
rm -rf "$WORK" && mkdir -p "$WORK/AppIcon.iconset"
swift make_icon.swift "$WORK/icon_1024.png"
for s in 16 32 128 256 512; do
    sips -z $s $s "$WORK/icon_1024.png" --out "$WORK/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
    d=$((s * 2))
    sips -z $d $d "$WORK/icon_1024.png" --out "$WORK/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$WORK/AppIcon.iconset" -o "$WORK/AppIcon.icns"
cp "$WORK/AppIcon.icns" ../Resources/AppIcon.icns
cp "$WORK/icon_1024.png" ./icon_1024.png
echo "Wrote Resources/AppIcon.icns and Icon/icon_1024.png"
