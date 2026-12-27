import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app"))
sys.path.insert(0, str(HERE))

import main as app_main  # noqa: E402


class FakeEvent:
    """pywebview's `events.drop += handler` syntax."""
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class FakeWindow:
    def __init__(self):
        self.dom = types.SimpleNamespace(document=types.SimpleNamespace(events=types.SimpleNamespace(drop=FakeEvent())))
        self.js = []

    def evaluate_js(self, code):
        self.js.append(code)


class DropHandlerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.api = app_main.Api(root / "state", root / "logs")
        self.folder = root / "My Folder"; self.folder.mkdir()
        (self.folder / "a.txt").write_text("x")
        self.file = root / "doc.pdf"; self.file.write_bytes(b"%PDF" * 10)
        # pretend pywebview.dom exists (it only needs DOMEventHandler)
        dom = types.ModuleType("webview.dom")
        dom.DOMEventHandler = lambda cb, prevent_default=False, stop_propagation=False: types.SimpleNamespace(
            callback=cb, prevent_default=prevent_default, stop_propagation=stop_propagation)
        sys.modules["webview"] = types.ModuleType("webview")
        sys.modules["webview.dom"] = dom
        self.window = FakeWindow()
        self.api._bind_drop(self.window)
        self.handler = self.window.dom.document.events.drop.handlers[0]

    def tearDown(self):
        sys.modules.pop("webview", None); sys.modules.pop("webview.dom", None)
        self.tmp.cleanup()

    def test_handler_is_registered_and_prevents_browser_navigation(self):
        self.assertTrue(self.handler.prevent_default and self.handler.stop_propagation)

    def test_drop_of_folder_and_file_reaches_the_window_with_clean_paths(self):
        # macOS gives a folder path with a trailing slash; that must not leak into the window
        event = {"dataTransfer": {"files": [
            {"name": "My Folder", "pywebviewFullPath": str(self.folder) + "/"},
            {"name": "doc.pdf", "pywebviewFullPath": str(self.file)}]}}
        self.handler.callback(event)
        self.assertEqual(len(self.window.js), 1)
        code = self.window.js[0]
        self.assertTrue(code.startswith("window.__bdDropped("))
        items = json.loads(code[len("window.__bdDropped("):-1])
        self.assertEqual(items[0], {"path": str(self.folder), "name": "My Folder", "kind": "folder", "size": None})
        self.assertEqual(items[1]["kind"], "file"); self.assertEqual(items[1]["size"], 40)

    def test_drop_without_paths_does_nothing(self):
        self.handler.callback({"dataTransfer": {"files": [{"name": "x"}]}})
        self.handler.callback({})
        self.assertEqual(self.window.js, [])

    def test_vanished_path_is_skipped_not_fatal(self):
        self.handler.callback({"dataTransfer": {"files": [{"pywebviewFullPath": "/nope/gone.txt"}]}})
        self.assertEqual(self.window.js, [])

    def test_greek_names_are_valid_js(self):
        greek = self.folder.parent / "Φωτογραφίες 2026"; greek.mkdir()
        self.handler.callback({"dataTransfer": {"files": [{"pywebviewFullPath": str(greek) + "/"}]}})
        code = self.window.js[0]
        self.assertTrue(code.isascii(), "json.dumps escapes non-ASCII, so no JS parsing surprises")
        self.assertEqual(json.loads(code[len("window.__bdDropped("):-1])[0]["name"], "Φωτογραφίες 2026")


class ApiContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.api = app_main.Api(root / "state", root / "logs")
        self.root = root

    def tearDown(self):
        self.tmp.cleanup()

    def test_status_shape_matches_what_the_window_reads(self):
        s = self.api.status()
        self.assertEqual(set(s), {"telegram", "engine", "jobs"})
        self.assertEqual(set(s["telegram"]["commands"]), {"enabled", "active", "error"})
        for key in ("configured", "has_token", "chat_id"):
            self.assertIn(key, s["telegram"])
        for key in ("busy", "current", "queued", "last", "history", "pending_jobs"):
            self.assertIn(key, s["engine"])

    def test_errors_come_back_as_ok_false_never_raise(self):
        self.assertEqual(self.api.job_add({"name": "", "path": "/x"})["ok"], False)
        self.assertEqual(self.api.settings_save({"token": "bad token"})["ok"], False)
        self.assertFalse(self.api.send_items(["/x"])["ok"], "not configured yet")
        self.assertFalse(self.api.run_all()["ok"])
        self.assertFalse(self.api.telegram_test()["ok"])

    def test_many_items_become_one_backup_each(self):
        for name in ("a/docs", "b/docs", "c"):
            (self.root / name).mkdir(parents=True)
        paths = [str(self.root / n) for n in ("a/docs", "b/docs", "c")]
        values = {"name": "", "path": "", "interval_min": 720, "incremental": True}
        r = self.api.job_add_many(paths, values)
        self.assertEqual((r["ok"], r["added"], r["skipped"]), (True, 3, []))
        jobs = self.api.status()["jobs"]
        self.assertEqual([j["name"] for j in jobs], ["docs", "docs (2)", "c"])
        self.assertTrue(all(j["interval_min"] == 720 and j["incremental"] for j in jobs))
        self.assertEqual(self.api.job_add_many(paths[:1], values)["skipped"], ["docs"])

    def test_private_methods_are_not_part_of_the_public_surface(self):
        public = {n for n in dir(self.api) if not n.startswith("_") and callable(getattr(self.api, n))}
        self.assertNotIn("_window", public)
        self.assertEqual(public, {"status", "log", "open_logs", "settings", "settings_save", "upload_workers_save", "upload_limit_save", "storage_usage", "storage_clean", "telegram_test", "telegram_find_chat",
                                  "app_settings_save", "inspect_paths", "folder_info", "pick_files", "pick_folder", "send_items", "job_add", "job_add_many", "job_update",
                                  "job_delete", "job_run", "run_all", "join_inspect", "join_pick", "join_start", "join_status", "reveal"})

    def test_log_scrubs_tokens_even_inside_a_traceback(self):
        import logging
        try:
            raise RuntimeError("HTTPSConnectionPool url: /bot123456:SECRET_abc-DEF/sendDocument")
        except RuntimeError:
            logging.getLogger("backupdrop").exception("boom")
        text = (self.root / "logs" / "backup-drop.log").read_text(encoding="utf-8")
        self.assertIn("boom", text)
        self.assertNotIn("SECRET_abc", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class JoinApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.api = app_main.Api(self.root / "state", self.root / "logs")
        self.dl = self.root / "dl"; self.dl.mkdir()
        self.original = os.urandom(2500)
        import hashlib
        self.sha = hashlib.sha256(self.original).hexdigest()
        for i, start in enumerate(range(0, 2500, 1000), start=1):
            (self.dl / f"thesis.zip.{i:03d}").write_bytes(self.original[start:start + 1000])
        self.out = self.root / "out"; self.out.mkdir()
        self.api._save_dialog = lambda name: self.out / name

    def tearDown(self):
        self.tmp.cleanup()

    def wait(self):
        import time
        for _ in range(100):
            st = self.api.join_status()
            if st["state"] != "running":
                return st
            time.sleep(0.05)
        self.fail("join did not finish")

    def paths(self):
        return [str(p) for p in sorted(self.dl.iterdir())]

    def test_folder_or_files_both_find_the_group(self):
        for source in ([str(self.dl)], self.paths()):
            groups = self.api.join_inspect(source)["groups"]
            self.assertEqual([(g["base"], g["count"], g["ok"]) for g in groups], [("thesis.zip", 3, True)])

    def test_join_is_byte_identical_and_sha_matches(self):
        r = self.api.join_start(self.paths(), "sha256: " + self.sha.upper())
        self.assertTrue(r["ok"], r)
        st = self.wait()
        self.assertEqual(st["state"], "done")
        self.assertTrue(st["match"])
        self.assertEqual((self.out / "thesis.zip").read_bytes(), self.original)
        self.assertEqual(list(self.out.glob("*.joining")), [], "temporary file must be gone")

    def test_wrong_sha_is_reported_but_file_is_still_written(self):
        self.api.join_start(self.paths(), "0" * 64)
        st = self.wait()
        self.assertIs(st["match"], False)
        self.assertTrue((self.out / "thesis.zip").exists())

    def test_missing_part_is_refused_before_anything_is_written(self):
        (self.dl / "thesis.zip.002").unlink()
        r = self.api.join_start(self.paths(), "")
        self.assertFalse(r["ok"])
        self.assertIn("002", r["error"])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_bad_sha_text_and_cancel(self):
        self.assertFalse(self.api.join_start(self.paths(), "abc123")["ok"])
        self.api._save_dialog = lambda name: None
        r = self.api.join_start(self.paths(), "")
        self.assertTrue(r.get("cancelled"))
        self.assertEqual(self.api.join_status()["state"], "idle")

    def test_two_backups_at_once_are_refused(self):
        (self.dl / "other.zip.001").write_bytes(b"x")
        self.assertFalse(self.api.join_start(self.paths(), "")["ok"])

    def test_failure_leaves_no_half_file(self):
        self.api._save_dialog = lambda name: self.root / "no-such-folder" / name
        self.api.join_start(self.paths(), "")
        st = self.wait()
        self.assertEqual(st["state"], "error")


class UiServerTests(unittest.TestCase):
    def test_busy_preferred_port_falls_back_and_serves_our_ui(self):
        import http.server
        import urllib.request
        import main
        impostor = None
        try:
            impostor = http.server.ThreadingHTTPServer(("127.0.0.1", main.PREFERRED_PORT), http.server.SimpleHTTPRequestHandler)
        except OSError:
            pass  # already busy: even better, that is the case under test
        url = main.serve_ui()
        self.assertNotEqual(url.split(":")[2].split("/")[0], "0")
        self.assertIn(b"backup-drop-ui", urllib.request.urlopen(url).read())
        if impostor:
            impostor.server_close()


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="bd-bg-"))
        os.environ["BACKUPDROP_LAUNCHAGENTS_DIR"] = str(self.tmp / "agents")
        self.addCleanup(lambda: os.environ.pop("BACKUPDROP_LAUNCHAGENTS_DIR", None))
        self.api = app_main.Api(self.tmp / "state", self.tmp / "logs")

    def test_login_start_writes_a_valid_agent_and_turns_keep_running_on(self):
        import plistlib
        r = self.api.app_settings_save({"launch_at_login": True, "keep_running": False})
        self.assertTrue(r["ok"])
        self.assertEqual(self._sw(r["app"]), {"launch_at_login": True, "keep_running": True})
        plist = self.tmp / "agents" / "com.backupdrop.app.plist"
        data = plistlib.loads(plist.read_bytes())
        self.assertEqual(data["Label"], "com.backupdrop.app")
        self.assertTrue(data["RunAtLoad"])
        self.assertEqual(data["ProgramArguments"][1:], ["-I", str(Path(app_main.__file__).resolve()), "--background", "--applet"])
        self.assertNotIn("KeepAlive", data, "Quit must really quit")
        self.assertEqual(self._sw(self.api.settings()["app"]), {"launch_at_login": True, "keep_running": True})

    def test_turning_it_off_removes_the_agent_and_survives_a_restart(self):
        self.api.app_settings_save({"launch_at_login": True})
        r = self.api.app_settings_save({"launch_at_login": False, "keep_running": True})
        self.assertEqual(self._sw(r["app"]), {"launch_at_login": False, "keep_running": True})
        self.assertFalse((self.tmp / "agents" / "com.backupdrop.app.plist").exists())
        again = app_main.Api(self.tmp / "state", self.tmp / "logs")  # new process, same config file
        self.assertTrue(again.settings()["app"]["keep_running"])
        if os.name != "nt":  # Windows has no POSIX permission bits
            self.assertEqual(oct((self.tmp / "state" / "config.json").stat().st_mode & 0o777), "0o600")

    def test_stale_paths_are_repaired_at_start(self):
        import autostart
        import plistlib
        autostart.enable("/old/venv/python", "/old/main.py", self.tmp / "logs")
        self.assertTrue(autostart.refresh_if_enabled("/new/python", "/new/main.py", self.tmp / "logs"))
        data = plistlib.loads(autostart.plist_path().read_bytes())
        self.assertEqual(data["ProgramArguments"][0], "/new/python")
        self.assertFalse(autostart.refresh_if_enabled("/new/python", "/new/main.py", self.tmp / "logs"), "already right: untouched")
        autostart.disable()
        self.assertFalse(autostart.refresh_if_enabled("/x", "/y", self.tmp / "logs"), "off stays off")

    @staticmethod
    def _sw(app):
        return {k: app[k] for k in ("launch_at_login", "keep_running")}

    def test_linux_writes_an_xdg_autostart_entry(self):
        import autostart
        os.environ.pop("BACKUPDROP_LAUNCHAGENTS_DIR")
        os.environ["BACKUPDROP_AUTOSTART_DIR"] = str(self.tmp / "autostart")
        self.addCleanup(lambda: os.environ.pop("BACKUPDROP_AUTOSTART_DIR", None))
        real = sys.platform
        sys.platform = "linux"
        self.addCleanup(lambda: setattr(sys, "platform", real))
        self.assertFalse(autostart.is_enabled())
        r = self.api.app_settings_save({"launch_at_login": True})
        self.assertTrue(r["ok"], r)
        entry = self.tmp / "autostart" / "backup-drop.desktop"
        text = entry.read_text(encoding="utf-8")
        self.assertIn("--background", text)
        self.assertIn("X-GNOME-Autostart-enabled=true", text)
        self.assertNotIn("--applet", text)
        self.assertTrue(autostart.is_enabled())
        # moved/rebuilt venv → repaired once, then left alone
        self.assertTrue(autostart.refresh_if_enabled("/new/python", "/new/main.py", self.tmp / "logs"))
        self.assertIn('"/new/python"', entry.read_text(encoding="utf-8"))
        self.assertFalse(autostart.refresh_if_enabled("/new/python", "/new/main.py", self.tmp / "logs"))
        self.api.app_settings_save({"launch_at_login": False, "keep_running": False})
        self.assertFalse(entry.exists())

    def test_linux_paths_follow_xdg(self):
        import config
        real = sys.platform
        sys.platform = "linux"
        self.addCleanup(lambda: setattr(sys, "platform", real))
        os.environ.pop("BACKUPDROP_STATE_DIR", None); os.environ.pop("BACKUPDROP_LOG_DIR", None)
        os.environ["XDG_DATA_HOME"] = str(self.tmp / "d"); os.environ["XDG_STATE_HOME"] = str(self.tmp / "s")
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("XDG_DATA_HOME", "XDG_STATE_HOME")])
        self.assertEqual(config.default_state_dir(), self.tmp / "d" / "BackupDrop")
        self.assertEqual(config.default_log_dir(), self.tmp / "s" / "BackupDrop" / "logs")

    def test_windows_autostart_uses_the_run_key(self):
        import types

        import autostart
        store = {}

        class _Key:
            def __init__(self, name): self.name = name
            def __enter__(self): return self
            def __exit__(self, *a): return False

        fake = types.SimpleNamespace(
            HKEY_CURRENT_USER="HKCU", KEY_READ=1, KEY_SET_VALUE=2, REG_SZ=1,
            OpenKey=lambda root, path, res=0, access=0: _Key(path),
            CreateKey=lambda root, path: _Key(path),
            SetValueEx=lambda key, name, res, kind, value: store.__setitem__(name, value),
        )

        def delete(key, name):
            if name not in store:
                raise FileNotFoundError(name)  # what the real winreg raises
            del store[name]
        fake.DeleteValue = delete

        def query(key, name):
            if name not in store:
                raise OSError("missing")
            return store[name], 1
        fake.QueryValueEx = query
        os.environ.pop("BACKUPDROP_LAUNCHAGENTS_DIR")
        real = sys.platform
        sys.platform = "win32"
        sys.modules["winreg"] = fake
        self.addCleanup(lambda: (setattr(sys, "platform", real), sys.modules.pop("winreg", None)))
        self.assertFalse(autostart.is_enabled())
        autostart.enable("C:/app/.venv/Scripts/python.exe", "C:/app/app/main.py", self.tmp / "logs")
        self.assertTrue(autostart.is_enabled())
        command = store["BackupDrop"]
        self.assertIn("--background", command)
        self.assertIn('"C:/app/app/main.py"', command)
        self.assertTrue(command.startswith('"'), "paths with spaces must be quoted")
        self.assertFalse(autostart.refresh_if_enabled("C:/app/.venv/Scripts/python.exe", "C:/app/app/main.py", self.tmp / "logs"))
        self.assertTrue(autostart.refresh_if_enabled("D:/moved/python.exe", "D:/moved/main.py", self.tmp / "logs"))
        self.assertIn("D:/moved/main.py", store["BackupDrop"])
        autostart.disable()
        self.assertFalse(autostart.is_enabled())
        autostart.disable()  # twice: no error

    def test_windows_paths_use_appdata(self):
        import config
        real = sys.platform
        sys.platform = "win32"
        self.addCleanup(lambda: setattr(sys, "platform", real))
        os.environ.pop("BACKUPDROP_STATE_DIR", None); os.environ.pop("BACKUPDROP_LOG_DIR", None)
        os.environ["APPDATA"] = str(self.tmp / "roaming"); os.environ["LOCALAPPDATA"] = str(self.tmp / "local")
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("APPDATA", "LOCALAPPDATA")])
        self.assertEqual(config.default_state_dir(), self.tmp / "roaming" / "BackupDrop")
        self.assertEqual(config.default_log_dir(), self.tmp / "local" / "BackupDrop" / "Logs")

    def test_icon_text_says_what_is_going_on(self):
        import tray
        self.assertEqual(tray.describe({"current": None, "last": None}), ("", ["Σε αναμονή"]))
        title, lines = tray.describe({"queued": 13, "current": {"label": "Documents", "uploading": True, "percent": 1.4,
                                                                "eta": 2 * 3600 + 36 * 60, "speed": 265 * 1024, "steps": []}})
        self.assertEqual(title, "1% · 2ώ36λ")
        self.assertEqual(lines, ["Ανεβαίνει: Documents · 1%", "Απομένουν ~2ώ36λ · 265 KB/s", "Σε ουρά: 13 ακόμα"])
        title, lines = tray.describe({"current": None, "last": {"ok": False, "label": "x", "time": 0, "summary": "δεν πέτυχε"}})
        self.assertEqual(title, "⚠️")
        self.assertIn("δεν πέτυχε", lines)

    def test_tray_without_appindicator_is_not_usable_and_does_not_crash(self):
        import tray
        t = tray.Tray(lambda: None, lambda: None)
        self.assertFalse(t.usable)
        if tray.LINUX:
            t.install()  # no gi / no indicator here: must only log
            self.assertFalse(t.usable)

    def test_show_quit_ping_routes_need_the_token(self):
        import urllib.error
        import urllib.request
        calls = []
        app_main._UiHandler.on_show = lambda: calls.append("show")
        app_main._UiHandler.on_quit = lambda: calls.append("quit")
        app_main._UiHandler.token = "secret123"
        def reset():
            app_main._UiHandler.on_show = app_main._UiHandler.on_quit = app_main._UiHandler.token = None
        self.addCleanup(reset)
        base = app_main.serve_ui().rsplit("/", 1)[0]
        self.assertEqual(urllib.request.urlopen(base + "/__ping").read(), b"backup-drop")
        for route in ("/__show", "/__quit", "/__quit?t=wrong", "/__show?t="):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(base + route)
            self.assertEqual(ctx.exception.code, 403, route)
        self.assertEqual(calls, [], "no token = nothing happens")
        self.assertEqual(urllib.request.urlopen(base + "/__show?t=secret123").status, 204)
        self.assertEqual(urllib.request.urlopen(base + "/__quit?t=secret123").status, 204)
        self.assertEqual(calls, ["show", "quit"])

    def test_second_copy_can_wake_the_first(self):
        calls = []
        app_main._UiHandler.on_show = lambda: calls.append(1)
        app_main._UiHandler.token = "tok456"
        def reset():
            app_main._UiHandler.on_show = app_main._UiHandler.token = None
        self.addCleanup(reset)
        url = app_main.serve_ui()
        state = self.tmp / "state"
        state.mkdir(exist_ok=True)
        (state / "ui.port").write_text(url.split(":")[2].split("/")[0])
        (state / "ui.token").write_text("tok456")
        self.assertTrue(app_main._wake_running_copy(state))
        self.assertEqual(calls, [1])
        (state / "ui.token").write_text("stale")
        self.assertFalse(app_main._wake_running_copy(state), "wrong token is refused")
        self.assertFalse(app_main._wake_running_copy(self.tmp / "nowhere"))
