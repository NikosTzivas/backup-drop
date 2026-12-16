"""Start Backup Drop when you log in (macOS: a LaunchAgent; Linux: an XDG autostart .desktop file; Windows: the per-user Run registry key), without a window.

macOS starts every file in ~/Library/LaunchAgents at login. Ours holds one thing: run THIS project's Python on
app/main.py with --background. The file is the single source of truth: it exists = "Start with Mac" is on.
"""
from __future__ import annotations

import os
import plistlib
import sys
import tempfile
from pathlib import Path
from typing import Optional

LABEL = "com.backupdrop.app"
ENV_DIR = "BACKUPDROP_LAUNCHAGENTS_DIR"  # tests (and only tests) point this somewhere harmless


def agents_dir() -> Path:
    override = os.environ.get(ENV_DIR)
    return Path(override) if override else Path.home() / "Library" / "LaunchAgents"


def plist_path() -> Path:
    return agents_dir() / f"{LABEL}.plist"


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "BackupDrop"


def _windows() -> bool:
    """Windows uses the per-user Run key in the registry. (Tests set ENV_DIR and keep exercising the plist path.)"""
    return sys.platform.startswith("win") and not os.environ.get(ENV_DIR)


def _windows_command(python: str, main_py: str) -> str:
    """pythonw has no console window; the venv's python.exe is swapped for the pythonw.exe next to it."""
    exe = Path(python)
    quiet = exe.with_name("pythonw.exe")
    if exe.name.lower() == "python.exe" and quiet.exists():
        exe = quiet
    return f'"{exe}" -I "{main_py}" --background'


def _linux() -> bool:
    """Linux uses ~/.config/autostart/backup-drop.desktop. (Tests set ENV_DIR and keep exercising the plist path.)"""
    return sys.platform.startswith("linux") and not os.environ.get(ENV_DIR)


def desktop_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    override = os.environ.get("BACKUPDROP_AUTOSTART_DIR")
    return (Path(override) if override else base / "autostart") / "backup-drop.desktop"


def _desktop_text(python: str, main_py: str, log_dir: Path) -> str:
    def q(value: str) -> str:  # Exec= values: quote and escape per the Desktop Entry spec
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$").replace("%", "%%") + '"'
    return (
        "[Desktop Entry]\nType=Application\nName=Backup Drop\n"
        "Comment=Send files and folders to Telegram\n"
        f"Exec={q(python)} -I {q(main_py)} --background\n"
        "Terminal=false\nX-GNOME-Autostart-enabled=true\n"
        "X-GNOME-Autostart-Delay=8\n"  # let the panel/tray come up first
    )


def _supported() -> bool:
    return sys.platform == "darwin" or sys.platform.startswith(("linux", "win")) or bool(os.environ.get(ENV_DIR))


def _wanted(python: str, main_py: str, log_dir: Path) -> dict:
    return {
        "Label": LABEL,
        "ProgramArguments": [python, "-I", main_py, "--background", "--applet"],
        "RunAtLoad": True,
        "LimitLoadToSessionType": "Aqua",  # only in a normal logged-in desktop session
        "StandardOutPath": str(log_dir / "launch.log"),
        "StandardErrorPath": str(log_dir / "launch.log"),
        # a login-started job has no shell PATH
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
    }


def _run_value():
    """The registry value, or None."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            return winreg.QueryValueEx(key, RUN_VALUE)[0]
    except OSError:
        return None


def is_enabled() -> bool:
    if _windows():
        return _run_value() is not None
    return desktop_path().is_file() if _linux() else plist_path().is_file()


def _read() -> Optional[dict]:
    try:
        with open(plist_path(), "rb") as handle:
            data = plistlib.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None


def enable(python: str, main_py: str, log_dir: Path) -> None:
    """Writes the agent file. Deliberately does NOT launchctl-load it: the app is already running right now."""
    if not _supported():
        raise OSError("Η εκκίνηση με το σύστημα δουλεύει μόνο σε Mac ή Linux.")
    log_dir.mkdir(parents=True, exist_ok=True)
    if _windows():
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, _windows_command(python, main_py))
        return
    if _linux():
        target = desktop_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(_desktop_text(python, main_py, log_dir), encoding="utf-8")
        os.replace(tmp, target)
        return
    folder = agents_dir()
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(folder), prefix=".bd-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            plistlib.dump(_wanted(python, main_py, log_dir), handle)
        os.chmod(tmp, 0o644)
        os.replace(tmp, plist_path())  # atomic: login never sees a half-written file
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def disable() -> None:
    if _windows():
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, RUN_VALUE)
        except OSError:
            pass
        return
    try:
        (desktop_path() if _linux() else plist_path()).unlink()
    except FileNotFoundError:
        pass


def refresh_if_enabled(python: str, main_py: str, log_dir: Path) -> bool:
    """If you moved the project or rebuilt the venv, the saved paths go stale. Called at every start; returns True if fixed."""
    if not is_enabled():
        return False
    if _windows():
        if _run_value() == _windows_command(python, main_py):
            return False
        enable(python, main_py, log_dir)
        return True
    if _linux():
        wanted = _desktop_text(python, main_py, log_dir)
        try:
            if desktop_path().read_text(encoding="utf-8") == wanted:
                return False
        except OSError:
            pass
        enable(python, main_py, log_dir)
        return True
    current = (_read() or {}).get("ProgramArguments")
    if current == _wanted(python, main_py, log_dir)["ProgramArguments"]:
        return False
    enable(python, main_py, log_dir)
    return True
