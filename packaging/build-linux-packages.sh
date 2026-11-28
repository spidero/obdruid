#!/bin/sh
# Build obdruid_<version>_<arch>.deb and obdruid-<version>-1.<arch>.rpm from the PyInstaller folder dist/OBDruid.
# Usage (repository root):  pyinstaller --noconfirm packaging/obdruid.spec && sh packaging/build-linux-packages.sh
# Needs: curl and tar (to fetch nfpm once). Output: dist/*.deb, dist/*.rpm
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NFPM_VERSION="2.49.0"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/src/obdruid/__init__.py")"
case "$(uname -m)" in
    x86_64) PKG_ARCH=amd64; NFPM_ARCH=x86_64 ;;
    aarch64|arm64) PKG_ARCH=arm64; NFPM_ARCH=arm64 ;;
    *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac
NFPM="$ROOT/build/nfpm-$NFPM_VERSION-$NFPM_ARCH/nfpm"

[ -x "$ROOT/dist/OBDruid/obdruid" ] || { echo "dist/OBDruid/obdruid not found - run pyinstaller first" >&2; exit 1; }

if [ ! -x "$NFPM" ]; then
    mkdir -p "$(dirname "$NFPM")"
    curl -fsSL "https://github.com/goreleaser/nfpm/releases/download/v$NFPM_VERSION/nfpm_${NFPM_VERSION}_Linux_$NFPM_ARCH.tar.gz" \
        | tar -xz -C "$(dirname "$NFPM")" nfpm
fi

cd "$ROOT"
for packager in deb rpm; do
    VERSION="$VERSION" PKG_ARCH="$PKG_ARCH" "$NFPM" package --config packaging/nfpm.yaml --packager "$packager" --target dist/
done
ls -l dist/*.deb dist/*.rpm
