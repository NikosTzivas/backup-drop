"""Opens the window in a real Chrome with a fake Python API and takes screenshots + checks the interactions.

    python3 tests/ui_preview.py  <output folder>
Needs: pip install playwright (and a Chrome/Chromium). It never touches Telegram or your files.
"""
import os
import shutil
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
INDEX = (ROOT / "app" / "ui" / "index.html").as_uri()
MOCK = (ROOT / "tests" / "ui_mock.js").read_text()
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/ui-shots")
OUT.mkdir(parents=True, exist_ok=True)

CHROME = os.environ.get("CHROME_PATH") or next(filter(None, (shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser"))), None)

NOW = time.time()
STEPS_DONE = [
    {"id": 1, "title": "Zip", "detail": "1284 αρχεία → 172.4 MB", "status": "ok"},
    {"id": 2, "title": "Σπάσιμο", "detail": "thesis.zip: 4 μέρη (όριο Telegram 50 MB)", "status": "ok"},
    {"id": 3, "title": "Αποστολή thesis.zip (1/4)", "detail": "49.0 MB ✓", "status": "ok"},
    {"id": 4, "title": "Αποστολή thesis.zip (2/4)", "detail": "63% · 30.9 MB / 49.0 MB", "status": "run"},
]
HISTORY = [
    {"id": "a1", "time": NOW - 600, "label": "thesis", "source": "Πρόγραμμα", "ok": True, "skipped": False, "summary": "Στάλθηκαν 4 αρχεία (172 MB): thesis-20261212-184012.zip", "bytes": 1, "parts": 4},
    {"id": "a2", "time": NOW - 4000, "label": "report.pdf", "source": "Drag & drop", "ok": True, "skipped": False, "summary": "Στάλθηκαν 1 αρχεία (2.3 MB): report.pdf", "bytes": 1, "parts": 1},
    {"id": "a3", "time": NOW - 9000, "label": "Φωτογραφίες", "source": "Εντολή Telegram", "ok": False, "skipped": False, "summary": "Δεν υπάρχει σύνδεση με το Telegram. Έλεγξε το internet.", "bytes": 0, "parts": 0},
    {"id": "a4", "time": NOW - 12000, "label": "notes", "source": "Πρόγραμμα", "ok": True, "skipped": True, "summary": "Καμία αλλαγή, δεν στάλθηκε τίποτα.", "bytes": 0, "parts": 0},
]
JOBS = [
    {"id": "j1", "name": "thesis", "path": "/Users/alex/Projects/thesis", "interval_min": 60, "enabled": True, "only_if_changed": True, "last_ok": True, "last_ok_at": NOW - 600, "last_error": "", "next_run": NOW + 3000},
    {"id": "j2", "name": "Φωτογραφίες", "path": "/Users/alex/Pictures/2026", "interval_min": None, "enabled": True, "only_if_changed": False, "last_ok": False, "last_ok_at": 0, "last_error": "Δεν υπάρχει σύνδεση με το Telegram. Έλεγξε το internet.", "next_run": None},
    {"id": "j3", "name": "notes", "path": "/Users/alex/Documents/notes.md", "interval_min": 1440, "enabled": False, "only_if_changed": True, "last_ok": True, "last_ok_at": NOW - 90000, "last_error": "", "next_run": None},
]


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1040, "height": 720}, device_scale_factor=float(os.environ.get("SCALE", "1")))
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.add_init_script(MOCK)
        page.goto(INDEX)
        page.wait_for_timeout(500)

        def shot(name):
            page.wait_for_timeout(350)
            page.screenshot(path=str(OUT / f"{name}.png"))

        # 1. nothing configured yet
        shot("01-first-run")
        assert page.locator("#btnSend").is_disabled(), "Send must be disabled before Telegram is set up"
        assert page.locator("#btnGoSettings").is_visible()

        # 2. configured + dropped items (what Python would push after a real drop)
        page.evaluate("""() => { const M = window.__mock; M.configured = true; M.chat = '555123';
            M.history = %s; M.jobs = %s; }""" % (__import__("json").dumps(HISTORY), __import__("json").dumps(JOBS)))
        page.wait_for_timeout(1200)
        page.evaluate("""() => window.__bdDropped([
            {path:'/Users/alex/Projects/thesis/', name:'thesis', kind:'folder', size:null},
            {path:'/Users/alex/Documents/report.pdf', name:'report.pdf', kind:'file', size:2400000},
            {path:'/Users/alex/Desktop/photo.heic', name:'photo.heic', kind:'file', size:3100000}])""")
        page.wait_for_timeout(500)
        shot("02-dropped-items")
        assert page.locator("#items li").count() == 3
        assert "1284" in page.locator("#items li").first.inner_text(), "folder info should arrive"
        assert page.locator("#btnSend").is_enabled()
        assert page.locator("#zipTogether").is_visible(), "'one zip' option shows for 2+ items"

        # duplicates are ignored
        page.evaluate("() => window.__bdDropped([{path:'/Users/alex/Documents/report.pdf', name:'report.pdf', kind:'file', size:1}])")
        assert page.locator("#items li").count() == 3

        # remove one, then send the rest
        page.locator("#items li").nth(2).locator("button").click()
        assert page.locator("#items li").count() == 2
        page.locator("#zipTogether").check()
        page.locator("#btnSend").click()
        page.wait_for_timeout(300)
        sent = page.evaluate("() => window.__mock.calls.filter(c => c[0]==='send_items')")
        assert sent and sent[0][1] == ["/Users/alex/Projects/thesis/", "/Users/alex/Documents/report.pdf"] and sent[0][2] is True, sent
        assert page.locator("#items li").count() == 0, "staged list clears after send"

        # 3. busy
        page.evaluate("""() => { const M = window.__mock; M.queued = 1; M.current = {id:'c1', label:'thesis', source:'Drag & drop',
            started: Date.now()/1000 - 42, percent: 38.5, steps: %s}; }""" % __import__("json").dumps(STEPS_DONE))
        page.wait_for_timeout(1300)
        shot("03-uploading")
        assert "ΣΤΕΛΝΕΙ" in page.locator("#runChip").inner_text()
        assert page.locator("#placeWire.moving").count() == 1

        # finished
        page.evaluate("""() => { const M = window.__mock; M.current = null; M.queued = 0;
            M.last = {id:'c1', time: Date.now()/1000, label:'thesis', ok:true, skipped:false, summary:'Στάλθηκαν 4 αρχεία (172 MB): thesis-20261212-184412.zip',
                      steps: %s.map(s => ({...s, status:'ok'}))}; }""" % __import__("json").dumps(STEPS_DONE))
        page.wait_for_timeout(1300)
        shot("04-done")
        # the result box must NOT be rebuilt on every poll (that replayed the check-mark animation)
        page.evaluate("() => { window.__mk = document.querySelector('#actResult .mark'); }")
        page.wait_for_timeout(2300)
        assert page.evaluate("() => window.__mk === document.querySelector('#actResult .mark')"), "result mark was rebuilt"

        # 4. jobs tab
        page.locator('.tab[data-tab="jobs"]').click()
        shot("05-jobs")
        assert page.locator("#jobList li").count() == 3

        # add a job through the form
        page.locator("#fName").fill("")
        page.locator("#fSave").click()
        page.wait_for_timeout(200)
        assert "όνομα" in page.locator("#formMsg").inner_text(), "empty name error must show"
        page.locator("#fName").fill("Project X")
        page.locator("#fPath").fill("/Users/alex/Projects/x")
        page.locator("#fEvery").select_option("custom")
        page.locator("#fCustom").fill("45")
        page.locator("#fSave").click()
        page.wait_for_timeout(1300)
        added = page.evaluate("() => window.__mock.calls.filter(c => c[0]==='job_add').pop()[1]")
        assert added["interval_min"] == 45 and added["name"] == "Project X", added
        assert added["incremental"] is False, "the incremental option is off unless ticked"
        assert page.locator("#jobList li").count() == 4

        # edit mode shows Save/Cancel; toggle off a job
        page.locator("#jobList li").first.locator('[data-act="edit"]').click()
        assert page.locator("#fSave .lbl").inner_text() == "Αποθήκευση" and page.locator("#fCancel").is_visible()
        shot("06-jobs-edit")
        page.locator("#fCancel").click()
        page.locator("#jobList li").first.locator(".gm-switch").click()
        page.wait_for_timeout(1300)
        assert page.evaluate("() => window.__mock.jobs[0].enabled") is False

        # delete asks first
        page.locator("#jobList li").nth(1).locator('[data-act="del"]').click()
        assert page.locator("#modal").is_visible()
        page.locator("#modalCancel").click()
        assert page.locator("#jobList li").count() == 4

        # 5. settings
        page.locator('.tab[data-tab="settings"]').click()
        shot("07-settings")
        # start-with-Mac: turning it on also turns "stay in background" on; turning "stay" off turns login off
        page.locator("#aLogin").check()
        page.wait_for_timeout(200)
        assert page.locator("#aKeep").is_checked(), "login start must imply keep running"
        assert "ξεκινά μόνο του" in page.locator("#appMsg").inner_text()
        shot("07b-settings-background")
        page.locator("#aKeep").uncheck()
        page.wait_for_timeout(200)
        assert not page.locator("#aLogin").is_checked(), "no background means no login start"
        page.locator("#sFind").click()
        page.wait_for_timeout(400)
        assert page.locator("#sChat").input_value() == "555123"
        page.locator("#sToken").fill("badtoken")
        page.locator("#sSave").click()
        page.wait_for_timeout(300)
        assert "token" in page.locator("#setMsg").inner_text().lower()
        page.locator("#sToken").fill("123456:ABCDEF")
        page.locator("#sSave").click()
        page.wait_for_timeout(500)
        assert "my_backup_bot" in page.locator("#setMsg").inner_text()

        # 6. log, dark, glass
        page.locator('.tab[data-tab="log"]').click()
        page.wait_for_timeout(300)
        assert "report.pdf" in page.locator("#logBox").inner_text()
        page.locator('.tab[data-tab="dash"]').click()
        page.locator("#btnTheme").click()
        shot("08-dark")
        page.locator("#btnGlass").click()
        page.wait_for_timeout(200)
        page.locator('.gm-chip', has_text="Mint").click()
        page.locator("#btnGlass").click()   # close the menu
        page.locator("#btnTheme").click()   # back to light
        shot("09-glass-light")
        page.locator("#btnTheme").click()
        shot("10-glass-dark")

        # 7. drag feedback
        page.evaluate("""() => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'a.txt'));
            document.dispatchEvent(new DragEvent('dragenter', {dataTransfer: dt, bubbles: true})); }""")
        assert page.locator("#dropzone.over").count() == 1
        page.evaluate("() => document.dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true}))")
        assert page.locator("#dropzone.over").count() == 0

        # 8. join tab: parts → check → join → sha result
        page.locator('.tab[data-tab="join"]').click()
        assert page.locator("#joinEmpty").is_visible() and page.locator("#btnJoinGo").is_hidden()
        page.evaluate("""() => { window.__mock.joinGroups = [{base: 'thesis.zip', paths: ['/d/thesis.zip.001', '/d/thesis.zip.002'], count: 2, bytes: 5000000, ok: false,
            problems: ['Λείπουν: 003'], warnings: []}]; }""")
        page.locator("#btnJoinFiles").click()
        page.wait_for_timeout(300)
        assert "Λείπουν: 003" in page.locator("#joinGroups").inner_text()
        assert page.locator("#btnJoinGo").is_disabled(), "incomplete parts must not be joinable"
        shot("12-join-missing")
        page.evaluate("""() => { window.__mock.joinGroups = [{base: 'thesis.zip', paths: ['/d/thesis.zip.001', '/d/thesis.zip.002', '/d/thesis.zip.003'], count: 3, bytes: 5000000, ok: true,
            problems: [], warnings: []}]; window.__mock.joinMatch = true; }""")
        page.locator("#btnJoinFolder").click()
        page.wait_for_timeout(300)
        assert page.locator("#btnJoinGo").is_enabled()
        assert "πλήρη" in page.locator("#joinGroups").inner_text()
        page.locator("#joinSha").fill("c740a661ca586fcdcbeb393d7401c17cc8fc2605ca69ffc1e73ac04a459bbc96")
        page.locator("#btnJoinGo").click()
        page.wait_for_selector("#joinResult:not([hidden])", timeout=5000)
        assert "ταιριάζει" in page.locator("#joinResult").inner_text()
        assert page.evaluate("() => window.__mock.calls.some(c => c[0] === 'join_start' && c[2] === 'c740a661ca586fcdcbeb393d7401c17cc8fc2605ca69ffc1e73ac04a459bbc96')")
        shot("13-join-done")
        page.locator("#joinResult button").click()
        assert page.evaluate("() => window.__mock.calls.some(c => c[0] === 'reveal')")
        # a drop while the join tab is open goes to the join list, not to the backup list
        before = page.locator("#items li").count()
        page.evaluate("() => window.__bdDropped([{path: '/d/thesis.zip.001', name: 'thesis.zip.001', kind: 'file', size: 1}])")
        page.wait_for_timeout(300)
        assert page.locator("#items li").count() == before and page.evaluate("() => window.__mock.calls.some(c => c[0] === 'join_inspect')")
        assert page.locator('.tab[data-tab="join"].active').count() == 1, "dropping must not leave the join tab"
        page.locator("#btnJoinClear").click()
        assert page.locator("#joinEmpty").is_visible()

        # hidden window: the page stops polling and drops its painting, and comes back when shown
        page.evaluate("() => window.__bdSleep(true)")
        assert page.evaluate("() => getComputedStyle(document.body).display") == "none", "body must be hidden while asleep"
        before_polls = page.evaluate("() => window.__mock.calls.filter(c => c[0] === 'status').length")
        page.wait_for_timeout(2500)
        assert page.evaluate("() => window.__mock.calls.filter(c => c[0] === 'status').length") == before_polls, "no polling while asleep"
        page.evaluate("() => window.__bdSleep(false)")
        assert page.evaluate("() => getComputedStyle(document.body).display") != "none", "body is back after waking"
        page.wait_for_timeout(300)
        assert page.evaluate("() => window.__mock.calls.filter(c => c[0] === 'status').length") > before_polls, "wake refreshes at once"

        # narrow window
        page.set_viewport_size({"width": 700, "height": 760})
        page.locator("#btnTheme").click()
        page.locator('.tab[data-tab="dash"]').click()
        shot("11-narrow")

        browser.close()
    real_errors = [e for e in errors if "favicon" not in e.lower()]
    print("console/page errors:", real_errors or "none")
    print("ALL UI CHECKS PASSED" if not real_errors else "UI checks passed but there were console errors")
    return 1 if real_errors else 0


if __name__ == "__main__":
    sys.exit(main())
