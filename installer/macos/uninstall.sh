#!/bin/sh
# keepsake uninstall for macOS. Run it in Terminal as yourself (not with sudo):
#   sh "/Library/Application Support/keepsake/uninstall.sh"
# Removes the plugin from Claude Code (only when it came from this folder) and this tool's old settings hooks, asks in
# a dialog whether to delete keepsake's data files (Cancel keeps them), and prints the one sudo command that removes
# the program files. Memory notes, the vault and the backup repository are never deleted.
# The desktop app first: it stops starting at login (removes its LaunchAgent) and quits.
APP="/Library/Application Support/keepsake"
SRC="$APP/plugin"
APPBUNDLE="/Applications/keepsake.app"
if [ "$(id -u)" = 0 ]; then echo "Run this as yourself, not with sudo."; exit 1; fi
if [ -x "$APPBUNDLE/Contents/MacOS/keepsake" ]; then
  "$APPBUNDLE/Contents/MacOS/keepsake" --disable-autostart || echo "The app could not turn off start at login."
  /usr/bin/osascript -e 'tell application id "io.github.keepsake.app" to quit' >/dev/null 2>&1 || true
fi
agent="$HOME/Library/LaunchAgents/keepsake.plist"  # what the app's start-at-login wrote; only when it is the app's
if [ -f "$agent" ] && grep -q "$APPBUNDLE/" "$agent"; then
  /bin/launchctl unload "$agent" >/dev/null 2>&1 || true
  rm -f "$agent"
fi
py=""
for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 \
         /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3; do
  [ -x "$c" ] || continue
  if [ "$c" = /usr/bin/python3 ] && ! /usr/bin/xcode-select -p >/dev/null 2>&1; then continue; fi
  if "$c" -I "$SRC/minstall.py" check >/dev/null 2>&1; then py=$c; break; fi
done
if [ -n "$py" ]; then
  "$py" -I "$SRC/minstall.py" unregister --source "$SRC"
  "$py" -I "$SRC/minstall.py" purge-dialog
else
  echo "No usable python3: remove the plugin yourself with: claude plugin uninstall keepsake@keepsake"
fi
echo
echo "Last step, removes the program files and the app (asks for your password):"
echo "  sudo rm -rf \"$APP\" \"$APPBUNDLE\" && sudo pkgutil --forget io.github.keepsake.pkg && sudo pkgutil --forget io.github.keepsake.app.pkg"
