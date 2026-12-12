#!/bin/sh
# Build the keepsake desktop app's Debian package: sh installer/linux/build.sh [OUT_DIR]   (default build/linux)
# Output: OUT_DIR/keepsake_<VERSION>_amd64.deb (/usr/bin/keepsake, the polkit action, a menu entry; Depends: python3).
# Needs Rust (rustup), Node (npm) and Tauri's Linux build packages (libwebkit2gtk-4.1-dev and friends: see
# .github/workflows/installers.yml). The keepsake plugin is not inside: install it first (installer/linux/README.md).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
out=${1:-$repo/build/linux}
version=$(tr -d '[:space:]' < "$repo/VERSION")
rm -rf "$out"
mkdir -p "$out"
# the release overlay: the binary is /usr/bin/keepsake, the package carries keepsake's VERSION
cat > "$out/tauri-release.json" <<JSON
{"version": "$version", "mainBinaryName": "keepsake"}
JSON
(cd "$repo/app" && npm ci --no-audit --no-fund >/dev/null &&
  npx tauri build --bundles deb --ci --config "$out/tauri-release.json")
deb=$(ls "$repo"/app/src-tauri/target/release/bundle/deb/keepsake_"$version"_*.deb)
cp "$deb" "$out/"
ls "$out"/keepsake_*.deb
