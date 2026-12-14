#!/usr/bin/env bash
# Backup Drop — installer for Linux Mint (and other Debian/Ubuntu-based systems).
#   scripts/install-linux.sh              install or update (your settings are never touched)
#   scripts/install-linux.sh --uninstall  remove the app (settings stay unless you also pass --purge)
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${XDG_DATA_HOME:-$HOME/.local/share}/backup-drop-app"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ENTRY="$APPS/backup-drop.desktop"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/backup-drop.desktop"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/BackupDrop"
LOGS="${XDG_STATE_HOME:-$HOME/.local/state}/BackupDrop/logs"

if [[ "${1:-}" == "--uninstall" ]]; then
  pkill -f "$DEST/app/main.py" 2>/dev/null || true
  rm -rf "$DEST" "$ENTRY" "$AUTOSTART"
  if [[ "${2:-}" == "--purge" ]]; then rm -rf "$DATA" "$LOGS"; echo "Settings and token were deleted too."; fi
  echo "Backup Drop was removed."
  exit 0
fi

echo "1/4 System packages (sudo will ask for your password)..."
if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update -qq
  sudo apt-get install -y python3 python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0
  # WebKitGTK: 4.1 on Mint 21/22, 4.0 on older systems
  sudo apt-get install -y gir1.2-webkit2-4.1 || sudo apt-get install -y gir1.2-webkit2-4.0
  # system-tray icon (optional: without it the app simply quits when you close the window)
  sudo apt-get install -y gir1.2-ayatanaappindicator3-0.1 || echo "Note: the tray package was not found. The app works, but without a tray icon (closing the window will quit it)."
else
  echo "apt was not found. Install by hand: python3-venv, PyGObject (gi), GTK 3, WebKit2GTK, AppIndicator."
fi

echo "2/4 Copying the app to $DEST ..."
mkdir -p "$DEST"
rm -rf "$DEST/app"
cp -R "$SRC/app" "$DEST/app"
cp "$SRC/requirements.txt" "$DEST/requirements.txt"
find "$DEST/app" -name __pycache__ -prune -exec rm -rf {} +

echo "3/4 Python environment..."
# --system-site-packages: the venv must see the system's PyGObject (gi); it cannot be pip-installed painlessly.
if [[ -x "$DEST/.venv/bin/python" ]] && ! "$DEST/.venv/bin/python" -c "import gi" >/dev/null 2>&1; then
  rm -rf "$DEST/.venv"
fi
[[ -x "$DEST/.venv/bin/python" ]] || /usr/bin/python3 -m venv --system-site-packages "$DEST/.venv"
"$DEST/.venv/bin/python" -m pip install --quiet --upgrade pip
"$DEST/.venv/bin/python" -m pip install --quiet -r "$DEST/requirements.txt"

"$DEST/.venv/bin/python" - <<'PY'
import gi
gi.require_version("Gtk", "3.0")
for v in ("4.1", "4.0"):
    try:
        gi.require_version("WebKit2", v); print("GTK + WebKit2", v, "found"); break
    except ValueError:
        pass
else:
    raise SystemExit("WebKit2GTK was not found (package gir1.2-webkit2-4.1)")
import webview, requests  # noqa: F401
print("pywebview ok")
PY

echo "4/4 Application menu entry..."
mkdir -p "$APPS" "$LOGS"
cat > "$ENTRY" <<DESK
[Desktop Entry]
Type=Application
Name=Backup Drop
Comment=Send files and folders to Telegram
Exec=sh -c 'exec "$DEST/.venv/bin/python" -I "$DEST/app/main.py" >> "$LOGS/launch.log" 2>&1'
Icon=$DEST/app/ui/assets/logo.png
Terminal=false
Categories=Utility;Archiving;
StartupNotify=false
DESK
chmod 644 "$ENTRY"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" >/dev/null 2>&1 || true

# if start-at-login was already on, point it at the new copy
if [[ -f "$AUTOSTART" ]]; then
  "$DEST/.venv/bin/python" - <<PY || true
import sys; sys.path.insert(0, "$DEST/app")
import autostart; from pathlib import Path
autostart.refresh_if_enabled("$DEST/.venv/bin/python", "$DEST/app/main.py", Path("$LOGS"))
PY
fi

echo
echo "Done. Open the application menu and search for Backup Drop."
echo "   Right click it and choose to add it to the panel if you want it on the taskbar."
echo "   Your settings live in $DATA and are never touched by updates."
