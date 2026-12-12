#!/bin/sh
# Build the unsigned keepsake .pkg: sh installer/macos/build.sh [OUT_DIR]   (default build/macos)
# Two components: the plugin (code-only payload, copied by python3) at /Library/Application Support/keepsake, and the
# desktop app (app/, Tauri) at /Applications/keepsake.app. The app needs Rust (rustup) and Node (npm); `npm ci` and
# the Rust targets come from their registries, pinned by app/package-lock.json and app/src-tauri/Cargo.lock.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
out=${1:-$repo/build/macos}
version=$(tr -d '[:space:]' < "$repo/VERSION")
rm -rf "$out"
app="$out/root"  # installed at /Library/Application Support/keepsake (the pkg never touches the folders above it)
mkdir -p "$app" "$out/scripts" "$out/resources" "$out/approot"
python3 -I "$repo/minstall.py" payload --src "$repo" --dest "$app/plugin" >/dev/null
cp "$here/uninstall.sh" "$app/uninstall.sh"
cp "$here/postinstall" "$out/scripts/postinstall"
chmod 755 "$app/uninstall.sh" "$out/scripts/postinstall"
cp "$repo/LICENSE" "$out/resources/LICENSE.txt"
cp "$here/welcome.html" "$here/conclusion.html" "$out/resources/"
sed "s/@VERSION@/$version/" "$here/distribution.xml" > "$out/distribution.xml"

# ---- the desktop app: one universal keepsake.app (Apple silicon and Intel). The release overlay names the binary
# `keepsake` (Contents/MacOS/keepsake) and stamps keepsake's VERSION; "-" is an ad-hoc signature (no identity, no
# notarisation: unsigned v1), which Apple silicon needs to run a universal binary at all.
cat > "$out/tauri-release.json" <<EOF
{"version": "$version", "mainBinaryName": "keepsake", "bundle": {"macOS": {"signingIdentity": "-"}}}
EOF
rustup target add aarch64-apple-darwin x86_64-apple-darwin >/dev/null
(cd "$repo/app" && npm ci --no-audit --no-fund >/dev/null &&
  npx tauri build --target universal-apple-darwin --bundles app --ci --config "$out/tauri-release.json")
built="$repo/app/src-tauri/target/universal-apple-darwin/release/bundle/macos/keepsake.app"
test -x "$built/Contents/MacOS/keepsake" || { echo "no $built/Contents/MacOS/keepsake" >&2; exit 1; }
ditto --norsrc --noextattr "$built" "$out/approot/keepsake.app"
# not relocatable: Installer must write /Applications/keepsake.app, never "update" a copy found elsewhere
pkgbuild --analyze --root "$out/approot" "$out/app-component.plist" >/dev/null
plutil -replace 0.BundleIsRelocatable -bool NO "$out/app-component.plist"

# reverse-DNS package ids; io.github.keepsake is a placeholder until the public repository (and its domain) exists
pkgbuild --root "$out/root" --scripts "$out/scripts" --identifier io.github.keepsake.pkg --version "$version" \
  --install-location "/Library/Application Support/keepsake" --ownership recommended "$out/keepsake-component.pkg" >/dev/null
pkgbuild --root "$out/approot" --component-plist "$out/app-component.plist" --identifier io.github.keepsake.app.pkg \
  --version "$version" --install-location "/Applications" --ownership recommended "$out/keepsake-app-component.pkg" >/dev/null
productbuild --distribution "$out/distribution.xml" --resources "$out/resources" --package-path "$out" \
  "$out/keepsake-$version.pkg" >/dev/null
echo "$out/keepsake-$version.pkg"
