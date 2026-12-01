#!/bin/bash
# Build Logik Firestorm.app from the Swift package.
#   ./build.sh            build into $TMPDIR/LogikFirestorm-build/Logik Firestorm.app
#   ./build.sh install    also copy it to /Applications (quits a running copy first)
#   ./build.sh package    also zip it into ../dist/LogikFirestorm.zip, to install on another Mac
set -euo pipefail
cd "$(dirname "$0")"
# Assemble on local disk: some network shares add file metadata that codesign rejects.
STAGE="${TMPDIR:-/tmp}/LogikFirestorm-build"
APP="$STAGE/Logik Firestorm.app"
VERSION=0.1

swift build -c release --arch arm64
BIN=$(swift build -c release --arch arm64 --show-bin-path)/LogikFirestorm

rm -rf "$STAGE"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/LogikFirestorm"
[ -f Resources/AppIcon.icns ] && cp Resources/AppIcon.icns "$APP/Contents/Resources/"   # icon: Icon/make_icon.sh
# The bridge itself, so the app can install it. -p keeps the modification dates the app
# uses to tell an update from an installed copy that is newer.
mkdir -p "$APP/Contents/Resources/bridge/web"
cp -p ../firestorm_hook.py ../firestorm_bridge.py ../firestorm_config.example.json "$APP/Contents/Resources/bridge/"
cp -p ../web/*.html ../web/*.css ../web/*.js "$APP/Contents/Resources/bridge/web/"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>tv.logik.firestorm</string>
    <key>CFBundleName</key><string>Logik Firestorm</string>
    <key>CFBundleDisplayName</key><string>Logik Firestorm</string>
    <key>CFBundleExecutable</key><string>LogikFirestorm</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>${VERSION}</string>
    <key>CFBundleVersion</key><string>${VERSION}</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>LSUIElement</key><true/>
    <!-- The bridge is plain http on 127.0.0.1 -->
    <key>NSAppTransportSecurity</key>
    <dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict>
</plist>
PLIST

codesign --force --deep --sign - "$APP"
echo "Built $APP"

if [ "${1:-}" = install ]; then
    pkill -x LogikFirestorm 2>/dev/null || true
    # Before the rename the app was Flame Bridge
    if [ -d "/Applications/Flame Bridge.app" ]; then
        pkill -x FlameBridge 2>/dev/null || true
        rm -rf "/Applications/Flame Bridge.app"
        echo "Removed /Applications/Flame Bridge.app"
    fi
    rm -rf "/Applications/Logik Firestorm.app"
    ditto "$APP" "/Applications/Logik Firestorm.app"
    echo "Installed /Applications/Logik Firestorm.app"
fi

if [ "${1:-}" = package ]; then
    mkdir -p ../dist
    rm -f ../dist/LogikFirestorm.zip
    # ditto keeps the signature intact through the zip and the network share
    ditto -c -k --keepParent "$APP" ../dist/LogikFirestorm.zip
    echo "Packaged $(cd ../dist && pwd)/LogikFirestorm.zip"
    echo "On the other Mac:"
    echo "  ditto -x -k \"$(cd ../dist && pwd)/LogikFirestorm.zip\" /Applications && open \"/Applications/Logik Firestorm.app\""
fi
