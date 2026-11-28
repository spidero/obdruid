#!/bin/sh
# Build OBDruid-<version>-macos-<arch>.dmg from dist/OBDruid.app (made by pyinstaller on macOS).
# Usage (repository root):  pyinstaller --noconfirm packaging/obdruid.spec && sh packaging/build-dmg.sh
# Needs: hdiutil (part of macOS). Output: dist/OBDruid-<version>-macos-<arch>.dmg
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/src/obdruid/__init__.py")"
case "$(uname -m)" in
    arm64) ARCH=arm64 ;;
    x86_64) ARCH=x86_64 ;;
    *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac
APP="$ROOT/dist/OBDruid.app"
STAGE="$ROOT/build/dmg"
OUT="$ROOT/dist/OBDruid-$VERSION-macos-$ARCH.dmg"

[ -x "$APP/Contents/MacOS/obdruid" ] || { echo "dist/OBDruid.app not found - run pyinstaller first" >&2; exit 1; }

rm -rf "$STAGE" "$OUT"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"          # drag the app here to install it
cp "$ROOT/LICENSE" "$STAGE/LICENSE.txt"
hdiutil create -volname "OBDruid $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$OUT"
echo "Built: $OUT"
