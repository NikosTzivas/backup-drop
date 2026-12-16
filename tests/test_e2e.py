"""End to end: the REAL window (HTML/JS in Chrome) + the REAL Python Api + a fake Telegram.

Only two things are replaced: WKWebView (Chrome is used) and pywebview's JS bridge (a tiny HTTP bridge does the same job).
Run:  python3 tests/test_e2e.py     (BACKUPDROP_SHOTS=/some/folder to also save a screenshot)
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app"))
sys.path.insert(0, str(HERE))

from fake_telegram import TOKEN, FakeTelegram  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

CHROME = next((p for p in ("/usr/bin/google-chrome", "/usr/bin/chromium", shutil.which("chromium") or "") if p and os.path.exists(p)), None)
INDEX = (HERE.parent / "app" / "ui" / "index.html").as_uri()
SHOTS = Path(os.environ["BACKUPDROP_SHOTS"]) if os.environ.get("BACKUPDROP_SHOTS") else None  # optional: save a screenshot there


def start_bridge(api):
    """Same job as pywebview: JS calls window.pywebview.api.<name>(...args), Python answers with JSON."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _cors(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "*")

        def do_OPTIONS(self):
            self.send_response(204); self._cors(); self.end_headers()

        def do_POST(self):
            name = self.path.rsplit("/", 1)[-1]
            args = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"[]")
            if name.startswith("_") or not callable(getattr(api, name, None)):
                body, status = {"ok": False, "error": f"no such api method {name}"}, 404
            else:
                body, status = getattr(api, name)(*args), 200
            raw = json.dumps(body).encode()
            self.send_response(status); self._cors()
            self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw)))
            self.end_headers(); self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@unittest.skipIf(sync_playwright is None or CHROME is None, "needs playwright and Chrome")
class EndToEnd(unittest.TestCase):
    def test_full_flow(self):
        import main as app_main
        tmp = Path(tempfile.mkdtemp())
        fake = FakeTelegram().start()
        api = app_main.Api(tmp / "state", tmp / "logs", scheduler_period=0.5, poll_seconds=1, pause_between_parts=0)
        api._store._data["settings"]["api_base"] = fake.url
        api._boot()
        bridge = start_bridge(api)
        bridge_url = f"http://127.0.0.1:{bridge.server_address[1]}"

        proj = tmp / "proj"; (proj / "src").mkdir(parents=True)
        (proj / "readme.md").write_text("# hello")
        (proj / "src" / "data.bin").write_bytes(os.urandom(20_000))
        loose = tmp / "loose.txt"; loose.write_text("loose file")

        init = """
          window.pywebview = { api: new Proxy({}, { get: (_, name) => (...args) =>
            fetch('%s/call/' + name, { method: 'POST', body: JSON.stringify(args) }).then(r => r.json()) }) };
        """ % bridge_url
        errors = []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
                page = browser.new_page(viewport={"width": 1040, "height": 760})
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                page.add_init_script(init)
                page.goto(INDEX)

                # 1. fresh start: needs setup, sending is blocked
                page.wait_for_function("document.querySelector('#runChip').textContent.includes('ΡΥΘΜΙΣΗ')", timeout=8000)
                self.assertTrue(page.locator("#btnSend").is_disabled())

                # 2. connect Telegram through the window (find chat id, save, test)
                page.locator('.tab[data-tab="settings"]').click()
                page.locator("#sToken").fill(TOKEN)
                fake.add_message(555, "hi")
                page.locator("#sFind").click()
                page.wait_for_function("document.querySelector('#sChat').value === '555'", timeout=8000)
                page.locator("#sSave").click()
                page.wait_for_function("document.querySelector('#setMsg').textContent.includes('test_bot')", timeout=8000)
                self.assertTrue(any("συνδέθηκε" in m["text"] for m in fake.messages))
                self.assertNotIn("TESTTOKEN", page.content(), "the token must never be visible in the page")
                if os.name != "nt":  # Windows has no POSIX permission bits
                    self.assertEqual((tmp / "state" / "config.json").stat().st_mode & 0o777, 0o600)
                page.wait_for_function("document.querySelector('#cmdChip').textContent.includes('ακούει')", timeout=15000)

                # 3. drop a folder and a file, choose "send"
                page.locator('.tab[data-tab="dash"]').click()
                page.evaluate("p => window.pywebview.api.inspect_paths(p).then(items => window.__bdDropped(items))", [str(proj) + "/", str(loose)])
                page.wait_for_function("document.querySelectorAll('#items li').length === 2")
                page.wait_for_function("document.querySelector('#items li .it-size').textContent.includes('2 αρχεία')", timeout=6000)
                page.locator("#btnSend").click()
                self.wait_for(lambda: len(fake.documents) >= 2)
                names = sorted(d["filename"] for d in fake.documents)
                self.assertTrue(names[0] == "loose.txt" and names[1].startswith("proj-") and names[1].endswith(".zip"), names)
                page.wait_for_function("document.querySelector('#histList').textContent.includes('2 στοιχεία')", timeout=8000)  # one drop = one task = one history row
                self.assertEqual(page.locator("#items li").count(), 0)
                self.assertEqual(list((tmp / "state" / "tmp").glob("*")), [], "temp zip must be deleted")

                # 4. an automatic backup: first run happens by itself, second says "nothing changed"
                before = len(fake.documents)
                page.locator('.tab[data-tab="jobs"]').click()
                page.locator("#fName").fill("proj")
                page.locator("#fPath").fill(str(proj))
                page.locator("#fSave").click()
                self.wait_for(lambda: len(fake.documents) == before + 1)
                page.wait_for_function("document.querySelector('#jobList li .j-meta').textContent.includes('✓')", timeout=8000)
                page.locator('#jobList li [data-act="run"]').click()
                page.locator('.tab[data-tab="dash"]').click()
                page.wait_for_function("document.querySelector('#histList').textContent.includes('Καμία αλλαγή')", timeout=8000)
                self.assertEqual(len(fake.documents), before + 1, "unchanged job must not send again")

                # 5. commands from Telegram: another chat is ignored, ours is obeyed
                fake.add_message(999, "/backup proj")
                time.sleep(1.5)
                self.assertEqual(len(fake.documents), before + 1)
                self.assertFalse(any("Ξεκινάω" in m["text"] for m in fake.messages), "stranger must get no answer")
                (proj / "readme.md").write_text("# changed")
                fake.add_message(555, "/backup proj")
                self.wait_for(lambda: len(fake.documents) == before + 2)
                self.wait_for(lambda: any("✅" in m["text"] and "proj" in m["text"] for m in fake.messages))

                # 6. a failing upload is shown, with the token hidden
                api._store.set_telegram("999:WRONG", None, None)
                page.evaluate("p => window.pywebview.api.send_items(p, false)", [str(loose)])
                page.wait_for_function("document.querySelector('#histList').textContent.includes('Unauthorized') || document.querySelector('#histList').textContent.includes('token')", timeout=10000)
                api._store.set_telegram(TOKEN, None, None)

                if SHOTS:
                    SHOTS.mkdir(parents=True, exist_ok=True)
                    page.wait_for_timeout(500)
                    page.screenshot(path=str(SHOTS / "e2e-final.png"))
                browser.close()
            log_text = (tmp / "logs" / "backup-drop.log").read_text(encoding="utf-8")
            self.assertNotIn("TESTTOKEN", log_text, "token leaked into the log")
        finally:
            api._shutdown(); bridge.shutdown(); fake.stop(); shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual([e for e in errors if "favicon" not in e.lower()], [])

    @staticmethod
    def wait_for(cond, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return
            time.sleep(0.1)
        raise AssertionError("timed out waiting for condition")


if __name__ == "__main__":
    unittest.main(verbosity=2)
