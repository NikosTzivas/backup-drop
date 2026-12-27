"""Backup Drop: the window, and the Python API the window talks to.

Start it with:   .venv/bin/python -I app/main.py      (or scripts/run.sh)

  window (HTML/JS)  <-- window.pywebview.api.* -->  Api  -->  Store / Engine / Scheduler / CommandListener
  drop on window    --> DOM drop event (real paths) --> Api._bind_drop --> window.__bdDropped([...])
"""
from __future__ import annotations

import faulthandler
import functools
import http.server
import json
import logging
import logging.handlers
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python -I does not add the script folder by itself

import autostart  # noqa: E402
import packer  # noqa: E402
import tray  # noqa: E402
from commands import CommandListener, Commander  # noqa: E402
import storage  # noqa: E402
from config import APP_NAME, VERSION, ConfigError, Store, default_log_dir, default_state_dir  # noqa: E402
from engine import Engine, Scheduler  # noqa: E402
from telegram_client import Telegram, TelegramError  # noqa: E402

log = logging.getLogger("backupdrop")
TOKEN_IN_TEXT = re.compile(r"bot\d+:[A-Za-z0-9_-]+")


class ScrubFormatter(logging.Formatter):
    """Whatever gets logged (even a traceback with a URL inside), a bot token never reaches the log file."""

    def format(self, record: logging.LogRecord) -> str:
        return TOKEN_IN_TEXT.sub("bot***", super().format(record))


def setup_logging(log_dir: Path) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / "backup-drop.log"
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(ScrubFormatter("%(asctime)s %(levelname)-5s %(message)s", "%d/%m %H:%M:%S"))
    for old in list(log.handlers):
        log.removeHandler(old)
        old.close()
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    return path


def safe(fn):
    """Every API method answers {ok: False, error: "..."} instead of raising, so the window can always show why."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except (ConfigError, TelegramError, packer.PackError) as error:
            return {"ok": False, "error": str(error)}
        except Exception as error:
            log.exception("api call %s failed", fn.__name__)
            return {"ok": False, "error": f"Απρόβλεπτο σφάλμα ({type(error).__name__}). Δες το Log."}
    return wrapper


class Api:
    """Public methods = callable from the window. Everything else starts with an underscore (hidden from the window)."""

    def __init__(self, state_dir: Optional[Path] = None, log_dir: Optional[Path] = None, *, scheduler_period: float = 15.0,
                 poll_seconds: int = 25, pause_between_parts: float = 1.1):
        self._state_dir = Path(state_dir or default_state_dir())
        self._log_dir = Path(log_dir or default_log_dir())
        self._log_file = setup_logging(self._log_dir)
        self._store = Store(self._state_dir / "config.json")
        self._engine = Engine(self._store, self._state_dir, log_dir=self._log_dir, pause_between_parts=pause_between_parts)
        self._scheduler = Scheduler(self._engine, self._store, period=scheduler_period)
        self._commander = Commander(self._engine, self._store)
        self._listener = CommandListener(self._store, self._commander, poll_seconds=poll_seconds)
        self._engine.on_finish = self._listener.notify_finished
        self._window = None
        self._tray = None
        self._quitting = False   # True only when you really chose Quit
        self._join = {"state": "idle"}  # progress of the "Ένωση" tab, polled by the window
        self._join_lock = threading.Lock()
        self._background = False  # True while the window is hidden and the app lives in the menu bar

    def _boot(self) -> None:
        self._engine.start()
        self._scheduler.start()
        self._listener.start()
        log.info("%s started", APP_NAME)

    def _shutdown(self) -> None:
        if getattr(self, "_tray", None) is not None:
            self._tray.close()
        self._scheduler.stop()
        self._listener.stop()
        self._engine.stop()

    def _telegram(self) -> Telegram:
        tg = self._store.telegram()
        return Telegram(tg["token"], tg["chat_id"], self._store.settings().get("api_base"))

    # ---------- state for the window ----------
    @safe
    def status(self):
        jobs = []
        for job in self._store.jobs():
            jobs.append({
                **{key: job.get(key) for key in ("id", "name", "path", "interval_min", "enabled", "only_if_changed", "incremental", "last_ok", "last_ok_at", "last_error")},
                "next_run": self._scheduler.next_run(job),
            })
        telegram = {**self._store.public_telegram(), "configured": self._store.is_configured(), "commands": self._listener.status()}
        return {"telegram": telegram, "engine": self._engine.status(), "jobs": jobs}

    @safe
    def log(self):
        try:
            lines = self._log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        return lines[-150:]

    @safe
    def open_logs(self):
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(self._log_dir)])
        elif sys.platform.startswith("win"):
            os.startfile(str(self._log_dir))  # Windows only
        elif sys.platform.startswith("linux"):
            try:
                subprocess.Popen(["xdg-open", str(self._log_dir)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                log.info("xdg-open not available")
        return {"ok": True}

    # ---------- disk ----------
    @safe
    def storage_usage(self):
        usage = storage.data_usage(self._state_dir, self._log_dir)
        cached = getattr(self, "_program_size", None)
        if cached is None or time.monotonic() - cached[0] > 60:  # thousands of files that rarely change
            cached = self._program_size = (time.monotonic(), storage.size_of(HERE.parent))
        usage["program"] = cached[1]
        usage["total"] = sum(usage.values())
        return {"ok": True, **usage}

    @safe
    def storage_clean(self):
        before = sum(storage.data_usage(self._state_dir, self._log_dir).values())
        if not self._engine.cleanup(everything=True):
            raise ConfigError("Τρέχει backup. Τα προσωρινά αρχεία χρειάζονται ακόμα· θα σβηστούν μόνα τους όταν τελειώσει.")
        return {"ok": True, "freed": max(0, before - sum(storage.data_usage(self._state_dir, self._log_dir).values()))}

    # ---------- telegram ----------
    @safe
    def settings(self):
        return {"telegram": self._store.public_telegram(), "app": self._app_state(), "version": VERSION,
                "upload_workers": self._store.upload_workers(),
                "upload_limit_kbs": self._store.upload_limit()[0], "night_unlimited": self._store.upload_limit()[1]}

    def _app_state(self) -> dict:
        tray_obj = getattr(self, "_tray", None)
        return {"launch_at_login": autostart.is_enabled(), "keep_running": self._store.keep_running(),
                "platform": "windows" if sys.platform.startswith("win") else ("linux" if sys.platform.startswith("linux") else "mac"),
                "tray": True if sys.platform == "darwin" else bool(tray_obj and tray_obj.usable)}

    @safe
    def app_settings_save(self, values):
        """Two switches. Start-with-Mac needs keep-running (otherwise closing the window would end the app), so it turns it on."""
        values = values or {}
        keep = bool(values.get("keep_running"))
        login = bool(values.get("launch_at_login"))
        if login:
            keep = True
            try:
                autostart.enable(sys.executable, str(HERE / "main.py"), self._log_dir)
            except OSError as error:
                raise ConfigError(str(error))
        else:
            autostart.disable()
        self._store.set_keep_running(keep)
        return {"ok": True, "app": self._app_state()}

    @safe
    def settings_save(self, values):
        self._store.set_telegram(values.get("token"), values.get("chat_id"), values.get("commands_enabled"))
        return {"ok": True}

    @safe
    def upload_workers_save(self, number):
        self._store.set_upload_workers(number)
        return {"ok": True}

    @safe
    def upload_limit_save(self, kbs, night_unlimited):
        self._store.set_upload_limit(kbs, night_unlimited)
        return {"ok": True}

    @safe
    def telegram_test(self):
        if not self._store.is_configured():
            raise ConfigError("Συμπλήρωσε token και Chat ID.")
        client = self._telegram()
        me = client.get_me()
        client.send_message("✅ Το Backup Drop συνδέθηκε. Γράψε /help για τις εντολές.")
        return {"ok": True, "bot": me.get("username", "")}

    @safe
    def telegram_find_chat(self):
        token = self._store.telegram().get("token", "")
        if not token:
            raise ConfigError("Βάλε πρώτα το token.")
        client = Telegram(token, "0", self._store.settings().get("api_base"))
        return {"ok": True, "chats": client.discover_chats()}

    # ---------- files ----------
    @staticmethod
    def _inspect(paths) -> list:
        """What the window needs to show a dropped item. Always a list (never an error dict), unreadable paths are skipped."""
        items = []
        for raw in paths or []:
            path = Path(raw)
            try:
                if path.is_dir():
                    items.append({"path": str(path), "name": path.name or str(path), "kind": "folder", "size": None})
                elif path.is_file():
                    items.append({"path": str(path), "name": path.name, "kind": "file", "size": path.stat().st_size})
            except OSError:
                continue
        return items

    @safe
    def inspect_paths(self, paths):
        return self._inspect(paths)

    @safe
    def folder_info(self, path):
        return packer.folder_stats(Path(path), 2.0, bool(self._store.settings().get("skip_junk", True)))

    def _dialog(self, folder: bool):
        import webview  # imported late so the logic can be tested without a GUI
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER" if folder else "OPEN", None)
        if kind is None:  # older pywebview
            kind = webview.FOLDER_DIALOG if folder else webview.OPEN_DIALOG
        result = self._window.create_file_dialog(kind, allow_multiple=True)
        return list(result) if result else []

    @safe
    def pick_files(self):
        return {"ok": True, "items": self._inspect(self._dialog(False))}

    @safe
    def pick_folder(self):
        return {"ok": True, "items": self._inspect(self._dialog(True))}

    @safe
    def send_items(self, paths, zip_together=False):
        return self._engine.submit_paths(list(paths or []), bool(zip_together), "drop")

    # ---------- join the downloaded parts back into one file ----------
    @safe
    def join_inspect(self, paths):
        return {"ok": True, "groups": packer.group_parts(paths)}

    @safe
    def join_pick(self, folder=False):
        return {"ok": True, "groups": packer.group_parts(self._dialog(bool(folder)))}

    def _save_dialog(self, name: str) -> Optional[Path]:
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "SAVE", None)
        if kind is None:
            kind = webview.SAVE_DIALOG
        downloads = Path.home() / "Downloads"
        result = self._window.create_file_dialog(
            kind, directory=str(downloads if downloads.is_dir() else Path.home()), save_filename=name)
        if not result:
            return None
        return Path(result if isinstance(result, (str, Path)) else result[0])

    @safe
    def join_start(self, paths, expected_sha=""):
        """Checks the parts again (never trust the window), asks where to save, then joins in a background thread."""
        groups = packer.group_parts(paths)
        if len(groups) != 1:
            raise ConfigError("Διάλεξε κομμάτια ενός μόνο backup.")
        group = groups[0]
        if not group["ok"]:
            raise ConfigError(" · ".join(group["problems"]))
        wanted = (expected_sha or "").strip()
        if wanted:
            found = packer.SHA_RE.search(wanted)
            if not found:
                raise ConfigError("Το sha256 πρέπει να έχει 64 χαρακτήρες (0-9, a-f). Κάνε επικόλληση από το σχόλιο του τελευταίου μέρους.")
            wanted = found.group(0).lower()
        with self._join_lock:
            if self._join.get("state") == "running":
                raise ConfigError("Τρέχει ήδη μια ένωση.")
        dest = self._save_dialog(group["base"])
        if dest is None:
            return {"ok": False, "cancelled": True, "error": "Ακυρώθηκε."}
        with self._join_lock:
            self._join = {"state": "running", "base": group["base"], "done": 0, "total": group["bytes"], "dest": str(dest)}

        def work():
            def progress(done, total):
                self._join["done"], self._join["total"] = done, total
            try:
                info = packer.join_parts(group["paths"], dest, progress)
                match = None if not wanted else (info["sha256"] == wanted)
                log.info("joined %s (%d parts, %d bytes) -> %s | sha256 %s", group["base"], group["count"], info["bytes"], dest,
                         "match" if match else ("MISMATCH" if match is False else "not compared"))
                self._join = {"state": "done", "base": group["base"], "dest": str(dest), "bytes": info["bytes"],
                              "sha256": info["sha256"], "match": match, "done": info["bytes"], "total": info["bytes"]}
            except (OSError, packer.PackError) as error:
                log.warning("join failed: %s", error)
                self._join = {"state": "error", "base": group["base"], "error": str(error)}

        threading.Thread(target=work, daemon=True, name="join").start()
        return {"ok": True}

    @safe
    def join_status(self):
        return dict(self._join)

    @safe
    def reveal(self, path):
        """Show a file in Finder (Mac) or open its folder (Linux)."""
        target = Path(path)
        if not target.exists():
            raise ConfigError("Το αρχείο δεν υπάρχει πια.")
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        elif sys.platform.startswith("win"):
            subprocess.Popen(["explorer", f"/select,{target}"])
        elif sys.platform.startswith("linux"):
            subprocess.Popen(["xdg-open", str(target.parent)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}

    # ---------- automatic backups ----------
    @safe
    def job_add(self, values):
        job = self._store.add_job(values)
        log.info("job added: %s (%s)", job["name"], job["path"])
        return {"ok": True, "id": job["id"]}

    @safe
    def job_add_many(self, paths, values):
        """One automatic backup per chosen file or folder, all with the same options. Each is named after its item."""
        jobs = self._store.jobs()
        known = {job["path"] for job in jobs}
        names = {job["name"].casefold() for job in jobs}
        added, skipped = 0, []
        for text in list(paths or []):
            path = Path(os.path.expanduser(str(text)))
            base = (path.name or "backup")[:50]
            if str(path) in known:
                skipped.append(base)
                continue
            name, number = base, 2
            while name.casefold() in names:
                name, number = f"{base} ({number})", number + 1
            job = self._store.add_job({**(values or {}), "name": name, "path": str(path)})
            log.info("job added: %s (%s)", job["name"], job["path"])
            known.add(job["path"])
            names.add(name.casefold())
            added += 1
        return {"ok": True, "added": added, "skipped": skipped}

    @safe
    def job_update(self, job_id, values):
        self._store.update_job(job_id, values)
        return {"ok": True}

    @safe
    def job_delete(self, job_id):
        return {"ok": self._store.delete_job(job_id)}

    @safe
    def job_run(self, job_id):
        return self._engine.submit_job(job_id, "job")

    @safe
    def run_all(self):
        jobs = self._store.jobs()
        if not jobs:
            return {"ok": False, "error": "Δεν έχεις αυτόματα backups ακόμα (tab Αυτόματα)."}
        results = [self._engine.submit_job(job["id"], "job") for job in jobs]
        failed = [r for r in results if not r.get("ok")]
        return failed[0] if failed else {"ok": True, "queued": len(results)}

    # ---------- drag & drop ----------
    def _bind_drop(self, window) -> None:
        """Drops carry real file paths only through pywebview's DOM events. The window then shows them as «selected»."""
        from webview.dom import DOMEventHandler

        def on_drop(event):
            files = (event.get("dataTransfer") or {}).get("files", [])
            paths = [f["pywebviewFullPath"] for f in files if f.get("pywebviewFullPath")]
            if not paths:
                log.warning("drop received but no paths came with it (%d items)", len(files))
                return
            items = self._inspect(paths)
            if items:
                window.evaluate_js(f"window.__bdDropped({json.dumps(items)})")

        window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)


def _windows_window_icon(window) -> None:
    """The taskbar and title bar show Python's icon unless the form gets one. Needs the .ico next to the logo."""
    try:
        from System import Action
        from System.Drawing import Icon
        form = window.native
        icon = Icon(str(HERE / "ui" / "assets" / "logo.ico"))
        form.Invoke(Action(lambda: setattr(form, "Icon", icon)))
    except Exception:
        log.info("window icon not set", exc_info=True)


def _windows_process_setup() -> None:
    """pythonw has no console (stdout/stderr are None) and would be grouped under Python's own taskbar identity."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w"))
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BackupDrop.App")
    except Exception:
        pass


def _prepare_window(window, api: Api, no_dock: bool = False, applet: bool = False) -> None:
    """Runs once the window exists: connect drag & drop, set the Dock icon and the menu-bar name."""
    try:
        api._bind_drop(window)
    except Exception:
        log.exception("drag & drop could not be connected")

    def mac_polish():
        if getattr(api, "_tray", None) is not None:
            api._tray.install()
        if sys.platform != "darwin":
            if api._background and not api._tray.usable:
                log.warning("started hidden but there is no tray icon: showing the window so the app is not lost")
                api._background = False
                window.show()
            if sys.platform.startswith("win"):
                _windows_window_icon(window)
            return  # everything below is macOS only
        if no_dock:
            tray.set_dock_visible(False, force=True)  # hidden start, or the applet owns the Dock icon: only the menu-bar icon
        # Two separate tries: if the name trick fails (that dictionary can be read-only), the icon must still be set.
        try:
            from AppKit import NSApplication, NSImage
            logo = HERE / "ui" / "assets" / "logo.png"
            image = NSImage.alloc().initWithContentsOfFile_(str(logo)) if logo.is_file() else None
            if image is not None:
                NSApplication.sharedApplication().setApplicationIconImage_(image)
        except Exception as error:  # not on a Mac, or PyObjC missing: the window still works
            log.info("dock icon not set: %s", error)
        try:
            from Foundation import NSBundle
            NSBundle.mainBundle().infoDictionary()["CFBundleName"] = APP_NAME
        except Exception as error:
            log.info("menu-bar app name not set: %s", error)

    try:
        from PyObjCTools import AppHelper
        AppHelper.callAfter(mac_polish)  # AppKit must be touched from the main thread
    except Exception:
        mac_polish()


def _single_instance(state_dir: Path):
    """Two copies would send every scheduled backup twice and fight over the bot's messages. The lock frees itself on exit (flock on Mac/Linux, msvcrt on Windows)."""
    state_dir.mkdir(parents=True, exist_ok=True)
    handle = open(state_dir / "app.lock", "a+")
    try:
        if sys.platform.startswith("win"):
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle

PREFERRED_PORT = 47615  # fixed on purpose: the window's saved theme belongs to this address; any busy port falls back to a free one


class _UiHandler(http.server.SimpleHTTPRequestHandler):
    """Serves only the app/ui folder, GET only, never cached, silent.
    Extra routes for the applet and for a second copy of the app: /__ping, /__show, /__quit (the last two need the token)."""

    on_show = None  # set by main() once the window exists
    on_quit = None
    token = None    # random per run; without it a web page in your browser could poke /__show or /__quit

    def _text(self, code: int, body: bytes = b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route, _, query = self.path.partition("?")
        if route == "/__ping":  # the applet asks "are you alive?"
            return self._text(200, b"backup-drop")
        if route in ("/__show", "/__quit"):
            given = query[2:] if query.startswith("t=") else ""
            if not _UiHandler.token or not secrets.compare_digest(given, _UiHandler.token):
                return self._text(403)
            hook = _UiHandler.on_show if route == "/__show" else _UiHandler.on_quit
            if hook:
                hook()
            return self._text(204)
        super().do_GET()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(HERE / "ui"), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):  # keep the terminal clean
        pass


def serve_ui() -> str:
    """Own little server for the UI. pywebview's built-in one picks a random port and, when that port is taken,
    the window silently shows whatever else answers there. Here: bind first, then prove the answer is ours."""
    server = None
    for port in (PREFERRED_PORT, 0):
        try:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _UiHandler)
            break
        except OSError as e:
            log.warning("UI port %s unavailable: %s", port, e)
    if server is None:
        raise RuntimeError("Δεν μπόρεσα να ανοίξω τοπικό server για το UI.")
    threading.Thread(target=server.serve_forever, daemon=True, name="ui-server").start()
    url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
    with urllib.request.urlopen(url, timeout=5) as r:
        if b"<!--backup-drop-ui-->" not in r.read():
            raise RuntimeError("Το UI server δεν επιστρέφει το Backup Drop UI.")
    log.info("UI served at %s", url)
    return url


def _enable_hang_dump(log_dir: Path) -> None:
    """If the app ever freezes: `kill -USR1 <pid>` makes it write what every thread is doing to hang-dump.log. Also logs hard crashes."""
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        dump = open(log_dir / "hang-dump.log", "a", buffering=1)
        faulthandler.enable(file=dump, all_threads=True)
        if hasattr(signal, "SIGUSR1"):
            faulthandler.register(signal.SIGUSR1, file=dump, all_threads=True, chain=False)
        dump.write(f"\n=== {APP_NAME} pid {os.getpid()} started {time.strftime('%d/%m %H:%M:%S')} ===\n")
    except Exception:
        log.exception("hang dump not available")


def _wake_running_copy(state_dir: Path) -> bool:
    """Another copy is running (maybe hidden in the menu bar): ask it to show its window."""
    try:
        port = int((state_dir / "ui.port").read_text().strip())
        token = (state_dir / "ui.token").read_text().strip()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/__show?t={token}", timeout=3):
            return True
    except Exception:
        return False


def main() -> int:
    if sys.platform.startswith("win"):
        _windows_process_setup()
    if "--version" in sys.argv:
        print(f"{APP_NAME} {VERSION}")
        return 0
    import webview  # imported late so the logic can be tested without a GUI

    background = "--background" in sys.argv
    applet = "--applet" in sys.argv  # started by "Backup Drop.app" (the applet): it owns the Dock icon, we only show the window
    if applet:
        tray.DOCK_MANAGED = False
    state_dir = default_state_dir()
    lock = _single_instance(state_dir)
    if lock is None:
        print(f"{APP_NAME} is already running." + (" Showing its window." if _wake_running_copy(state_dir) else ""))
        return 0
    api = Api()
    _enable_hang_dump(api._log_dir)
    api._boot()
    try:
        autostart.refresh_if_enabled(sys.executable, str(HERE / "main.py"), api._log_dir)
    except Exception:
        log.exception("could not refresh the start-with-Mac file")
    hidden = background and api._store.keep_running()  # only start hidden if "stay in background" is on
    url = serve_ui()
    token = secrets.token_hex(16)
    _UiHandler.token = token
    try:
        (state_dir / "ui.port").write_text(url.split(":")[2].split("/")[0])
        token_file = state_dir / "ui.token"
        token_file.write_text(token)
        os.chmod(token_file, 0o600)
    except OSError:
        log.exception("could not write the port/token files")
    window = webview.create_window(
        APP_NAME, url=url, js_api=api, hidden=hidden,
        width=1040, height=720, min_size=(760, 600), background_color="#f3f5f7",
    )
    api._window = window
    api._background = hidden

    def sleep_page(on: bool) -> None:
        """Tell the page to stop polling and painting (or to start again). evaluate_js waits for the UI thread, and this is
        called from it, so it runs on a helper thread."""
        def run():
            try:
                window.evaluate_js(f"window.__bdSleep && window.__bdSleep({'true' if on else 'false'})")
            except Exception:
                log.info("page sleep not applied", exc_info=True)
        threading.Thread(target=run, daemon=True, name="page-sleep").start()

    def show_window():
        api._background = False
        tray.set_dock_visible(True, activate=True)
        window.show()
        sleep_page(False)

    def hide_window():
        api._background = True
        sleep_page(True)
        window.hide()
        tray.set_dock_visible(False)

    def quit_app():
        def flow():
            state = api._engine.status()
            if state["busy"] or state["queued"]:
                show_window()
                if not window.create_confirmation_dialog(APP_NAME, "Τρέχει backup αυτή τη στιγμή. Αν βγεις τώρα θα διακοπεί. Να βγω;"):
                    return
            api._quitting = True
            window.destroy()
        threading.Thread(target=flow, daemon=True, name="quit").start()

    def watch_status():
        """Keeps the icon in the menu bar telling what is going on, so the window can stay closed."""
        while True:
            time.sleep(2)
            icon = api._tray
            if icon is None or not icon.usable:
                continue
            try:
                title, lines = tray.describe(api._engine.status())
                tray.call_on_main(lambda t=title, rows=lines: icon.update(t, rows))
            except Exception:
                log.exception("status for the icon failed")

    threading.Thread(target=watch_status, name="tray-status", daemon=True).start()
    _UiHandler.on_show = lambda: tray.call_on_main(show_window)
    _UiHandler.on_quit = lambda: quit_app()
    api._tray = tray.Tray(lambda: tray.call_on_main(show_window), quit_app, lambda: setattr(api, "_quitting", True))

    def on_closing():
        if api._quitting:
            return True
        if api._store.keep_running() and (sys.platform == "darwin" or api._tray.usable):
            hide_window()  # the red button only hides; schedules and Telegram commands keep working
            return False
        state = api._engine.status()
        if state["busy"] or state["queued"]:
            if not window.create_confirmation_dialog(APP_NAME, "Τρέχει backup αυτή τη στιγμή. Αν κλείσεις τώρα θα διακοπεί. Να κλείσει;"):
                return False
        return True

    try:
        window.events.closing += on_closing
    except Exception:
        log.info("close confirmation not available in this pywebview version")
    try:
        try:
            # private_mode=False lets the window remember the light/dark choice between runs.
            extra = {}
            if sys.platform.startswith("linux"):
                extra["icon"] = str(HERE / "ui" / "assets" / "logo.png")  # window icon (GTK/Qt only)
            webview.start(_prepare_window, (window, api, hidden or applet, applet), private_mode=False, **extra)
        except TypeError:
            webview.start(_prepare_window, (window, api, hidden or applet, applet))
    finally:
        api._shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
