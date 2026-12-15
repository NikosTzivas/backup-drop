#!/usr/bin/env bash
# Builds "Backup Drop.app" on this Mac:   ./scripts/build-mac.sh        (output: dist/Backup Drop.app)
#
# The app is a small stay-open applet that starts THIS project's Python (.venv) with app/main.py.
# So: do not move or delete the project folder after building (if you move it, run this script again).
# Logo: app/ui/assets/logo.png becomes the app icon.
set -euo pipefail

if [[ "$(uname)" != "Darwin" ]]; then echo "This builds a macOS app and has to run on the Mac." >&2; exit 2; fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/dist}"
APP="$OUT/Backup Drop.app"
LOGO="$ROOT/app/ui/assets/logo.png"

# ---- 1. Python environment (first time only) ----
PY=""
for candidate in /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then PY="$(command -v "$candidate")"; break; fi
done
if [[ -z "$PY" ]]; then echo "Python 3 was not found. Install it with:  brew install python" >&2; exit 2; fi
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Python 3.10 or newer is needed ($PY is older). Install a newer one with:  brew install python" >&2; exit 2
fi
if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  echo "Creating the Python environment (first time only, a few minutes: it installs pywebview and PyObjC)..."
  "$PY" -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/python" -m pip install --upgrade pip >/dev/null
  "$ROOT/.venv/bin/python" -m pip install -r "$ROOT/requirements.txt"
fi
if ! "$ROOT/.venv/bin/python" -c 'import webview, requests'; then
  echo "pywebview or requests is missing in .venv. Run:  $ROOT/.venv/bin/python -m pip install -r $ROOT/requirements.txt" >&2; exit 2
fi

# ---- 2. the app ----
# "Backup Drop.app" is a small stay-open applet (a stay-open AppleScript applet): THE APPLET is the app the Dock sees, so the
# Dock icon gets its running dot, and a click on it brings the window back. The window itself is app/main.py (Python), which the
# applet starts with --applet (no second Dock icon). Closing the applet (Dock > Quit) quits the Python app too.
rm -rf "$APP"
mkdir -p "$OUT"

esc() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
SRC_DIR="$(mktemp -d "${TMPDIR:-/tmp}/backupdrop-applet.XXXXXX")"
trap 'rm -rf "$SRC_DIR"' EXIT
cat > "$SRC_DIR/BackupDrop.applescript" <<APPLESCRIPT
property pythonBin : "$(esc "$ROOT/.venv/bin/python")"
property mainPy : "$(esc "$ROOT/app/main.py")"
property missed : 0

on stateDir()
	return (do shell script "echo \"\$HOME\"") & "/Library/Application Support/BackupDrop"
end stateDir

on run
	set missed to -4
	my openApp()
end run

on reopen
	set missed to -4
	my openApp()
end reopen

on openApp()
	if my isUp() then
		my callApp("__show")
	else
		my startApp()
	end if
end openApp

on startApp()
	set ok to do shell script "[ -x " & quoted form of pythonBin & " ] && echo y || echo n"
	if ok is "n" then
		display dialog "Backup Drop cannot start: its Python environment was not found (was the project folder moved?). Open Terminal in the project folder and run scripts/build-mac.sh again." buttons {"OK"} default button 1 with icon stop
		quit
		return
	end if
	do shell script "mkdir -p \"\$HOME/Library/Logs/BackupDrop\"; export PATH=/opt/homebrew/bin:/usr/local/bin:\$PATH; nohup " & quoted form of pythonBin & " -I " & quoted form of mainPy & " --applet >>\"\$HOME/Library/Logs/BackupDrop/launch.log\" 2>&1 </dev/null &"
end startApp

on isUp()
	try
		set d to my stateDir()
		set r to do shell script "p=\$(cat " & quoted form of (d & "/ui.port") & " 2>/dev/null); [ -n \"\$p\" ] && curl -s -m 2 \"http://127.0.0.1:\$p/__ping\" || true"
		return r is "backup-drop"
	on error
		return false
	end try
end isUp

on callApp(route)
	try
		set d to my stateDir()
		do shell script "p=\$(cat " & quoted form of (d & "/ui.port") & "); t=\$(cat " & quoted form of (d & "/ui.token") & "); curl -s -m 3 -o /dev/null \"http://127.0.0.1:\$p/" & route & "?t=\$t\""
	end try
end callApp

-- Every 3 s: if the Python app has really ended (menu-bar Quit, crash), the applet ends too, so the Dock dot never lies.
on idle
	if my isUp() then
		set missed to 0
	else
		set missed to missed + 1
		if missed > 3 then quit
	end if
	return 3
end idle

on quit
	my callApp("__quit")
	continue quit
end quit
APPLESCRIPT

if osacompile -s -o "$APP" "$SRC_DIR/BackupDrop.applescript"; then
  APPLET=1
  /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier com.local.backupdrop" "$APP/Contents/Info.plist" >/dev/null 2>&1 || true
else
  APPLET=0
  echo "osacompile failed: building the simple launcher instead (Dock shows a 'Python' icon with it)." >&2
  mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
  {
    echo '#!/bin/bash'
    echo 'export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"'
    echo 'LOGS="$HOME/Library/Logs/BackupDrop"; mkdir -p "$LOGS"'
    printf 'exec %q -I %q >>"$LOGS/launch.log" 2>&1\n' "$ROOT/.venv/bin/python" "$ROOT/app/main.py"
  } > "$APP/Contents/MacOS/BackupDrop"
  chmod +x "$APP/Contents/MacOS/BackupDrop"
  cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleExecutable</key><string>BackupDrop</string>
	<key>CFBundleIdentifier</key><string>com.local.backupdrop</string>
	<key>CFBundleName</key><string>Backup Drop</string>
	<key>CFBundleDisplayName</key><string>Backup Drop</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>CFBundleShortVersionString</key><string>1.0</string>
	<key>CFBundleVersion</key><string>1</string>
	<key>CFBundleIconFile</key><string>AppIcon</string>
	<key>LSMinimumSystemVersion</key><string>11.0</string>
	<key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST
fi

# ---- 3. the icon, from the logo ----
if [[ -f "$LOGO" ]]; then
  ICONSET="$(mktemp -d "${TMPDIR:-/tmp}/backupdrop-icon.XXXXXX")/AppIcon.iconset"
  mkdir -p "$ICONSET"
  for size in 16 32 128 256 512; do
    sips -z $size $size "$LOGO" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
    sips -z $((size * 2)) $((size * 2)) "$LOGO" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
  done
  if [[ "$APPLET" == "1" ]]; then
    iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/applet.icns"
    # Newer macOS reads the icon from an asset catalog the applet ships with; drop it so applet.icns is the one used.
    /usr/libexec/PlistBuddy -c "Delete :CFBundleIconName" "$APP/Contents/Info.plist" >/dev/null 2>&1 || true
    rm -f "$APP/Contents/Resources/Assets.car"
  else
    iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
  fi
  rm -rf "$(dirname "$ICONSET")"
else
  echo "No logo found at $LOGO: the app gets the default icon."
fi

# Ad-hoc signature (no developer account needed). Built on this Mac, so Gatekeeper does not block it.
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
touch "$APP"

echo "Built: $APP"
echo "Open it with:   open \"$APP\"        (or drag it to Applications)"
