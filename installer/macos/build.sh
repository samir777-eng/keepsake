#!/bin/sh
# Build the unsigned keepsake .pkg: sh installer/macos/build.sh [OUT_DIR]   (default build/macos)
# Uses only pkgbuild/productbuild and python3 (to copy the code-only payload); downloads nothing.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
out=${1:-$repo/build/macos}
version=$(tr -d '[:space:]' < "$repo/VERSION")
rm -rf "$out"
app="$out/root"  # installed at /Library/Application Support/keepsake (the pkg never touches the folders above it)
mkdir -p "$app" "$out/scripts" "$out/resources"
python3 -I "$repo/minstall.py" payload --src "$repo" --dest "$app/plugin" >/dev/null
cp "$here/uninstall.sh" "$app/uninstall.sh"
cp "$here/postinstall" "$out/scripts/postinstall"
chmod 755 "$app/uninstall.sh" "$out/scripts/postinstall"
cp "$repo/LICENSE" "$out/resources/LICENSE.txt"
cp "$here/welcome.html" "$here/conclusion.html" "$out/resources/"
sed "s/@VERSION@/$version/" "$here/distribution.xml" > "$out/distribution.xml"
# reverse-DNS package id; io.github.keepsake is a placeholder until the public repository (and its domain) exists
pkgbuild --root "$out/root" --scripts "$out/scripts" --identifier io.github.keepsake.pkg --version "$version" \
  --install-location "/Library/Application Support/keepsake" --ownership recommended "$out/keepsake-component.pkg" >/dev/null
productbuild --distribution "$out/distribution.xml" --resources "$out/resources" --package-path "$out" \
  "$out/keepsake-$version.pkg" >/dev/null
echo "$out/keepsake-$version.pkg"
