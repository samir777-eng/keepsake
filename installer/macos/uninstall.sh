#!/bin/sh
# keepsake uninstall for macOS. Run it in Terminal as yourself (not with sudo):
#   sh "/Library/Application Support/keepsake/uninstall.sh"
# Removes the plugin from Claude Code (only when it came from this folder) and this tool's old settings hooks, asks in
# a dialog whether to delete keepsake's data files (Cancel keeps them), and prints the one sudo command that removes
# the program files. Memory notes, the vault and the backup repository are never deleted.
APP="/Library/Application Support/keepsake"
SRC="$APP/plugin"
if [ "$(id -u)" = 0 ]; then echo "Run this as yourself, not with sudo."; exit 1; fi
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
echo "Last step, removes the program files (asks for your password):"
echo "  sudo rm -rf \"$APP\" && sudo pkgutil --forget io.github.keepsake.pkg"
