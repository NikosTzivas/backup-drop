import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app"))
sys.path.insert(0, str(HERE))

import ledger  # noqa: E402
import packer  # noqa: E402
import report  # noqa: E402
import storage  # noqa: E402
import throttle  # noqa: E402
import uploader  # noqa: E402
from commands import Commander, CommandListener  # noqa: E402
from config import ConfigError, Store  # noqa: E402
from engine import Engine, Scheduler  # noqa: E402
from fake_telegram import TOKEN, FakeTelegram  # noqa: E402
from telegram_client import Telegram, TelegramError  # noqa: E402

CHAT = "555"


def cut(path, directory, part_size):
    """Write the byte ranges of packer.plan_parts to disk (the app itself never does this: it uploads the ranges directly)."""
    directory.mkdir(parents=True, exist_ok=True)
    out = []
    data = Path(path).read_bytes()
    for part in packer.plan_parts(path, part_size):
        target = directory / part.name
        target.write_bytes(data[part.offset:part.offset + part.length])
        out.append(target)
    return out


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fake = FakeTelegram().start()
        self.state = self.root / "state"
        self.store = Store(self.state / "config.json")
        self.store.set_telegram(TOKEN, CHAT, True)
        self.store._data["settings"]["api_base"] = self.fake.url
        self.store._data["settings"]["upload_workers"] = 1  # in-order uploads; ParallelTests raises it
        self.clock = [1_000_000.0]
        self.engine = Engine(self.store, self.state, pause_between_parts=0, clock=lambda: self.clock[0])

    def tearDown(self):
        self.fake.stop()
        self.tmp.cleanup()

    def make_tree(self, name="proj"):
        base = self.root / name
        (base / "sub").mkdir(parents=True)
        (base / "a.txt").write_text("hello")
        (base / "sub" / "b.bin").write_bytes(os.urandom(5000))
        (base / ".DS_Store").write_bytes(b"junk")
        return base


class PackerTests(Base):
    def test_zip_folder_keeps_top_name_and_skips_junk(self):
        import zipfile
        src = self.make_tree()
        zp, info = packer.zip_paths([src], self.root / "out", "x.zip")
        names = sorted(zipfile.ZipFile(zp).namelist())
        self.assertEqual(names, ["proj/a.txt", "proj/sub/b.bin"])
        self.assertEqual(info["files"], 2)

    def test_zip_handles_pre_1980_timestamp(self):
        src = self.make_tree()
        os.utime(src / "a.txt", (0, 0))
        zp, _ = packer.zip_paths([src], self.root / "out", "x.zip")
        self.assertTrue(zp.exists())

    def test_empty_folder_is_an_error(self):
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaises(packer.PackError):
            packer.zip_paths([empty], self.root / "out", "x.zip")

    def test_zip_many_dedupes_same_names(self):
        import zipfile
        a = self.root / "one" / "f.txt"; a.parent.mkdir(); a.write_text("1")
        b = self.root / "two" / "f.txt"; b.parent.mkdir(); b.write_text("2")
        zp, _ = packer.zip_paths([a, b], self.root / "out", "m.zip")
        self.assertEqual(sorted(zipfile.ZipFile(zp).namelist()), sorted(["f.txt", "f-2.txt"]))

    def test_parts_are_byte_ranges_and_join_back_identical(self):
        big = self.root / "big.bin"
        big.write_bytes(os.urandom(2500))
        plan = packer.plan_parts(big, part_size=1000)
        self.assertEqual([p.name for p in plan], ["big.bin.001", "big.bin.002", "big.bin.003"])
        self.assertEqual([(p.offset, p.length) for p in plan], [(0, 1000), (1000, 1000), (2000, 500)])
        joined = b"".join(p.read_bytes() for p in cut(big, self.root / "parts", 1000))
        self.assertEqual(hashlib.sha256(joined).hexdigest(), sha(big))

    def test_small_file_is_one_part_with_its_own_name(self):
        small = self.root / "s.txt"; small.write_text("x")
        self.assertEqual(packer.plan_parts(small, 1000), [packer.Part(small, 0, 1, "s.txt")])

    def test_exact_multiple_has_no_empty_part(self):
        f = self.root / "e.bin"; f.write_bytes(b"a" * 2000)
        self.assertEqual(len(packer.plan_parts(f, 1000)), 2)

    def test_media_is_stored_and_text_is_deflated(self):
        import zipfile
        src = self.root / "m"; src.mkdir()
        (src / "photo.JPG").write_bytes(os.urandom(3000))
        (src / "notes.txt").write_text("abc " * 2000)
        zp, _ = packer.zip_paths([src], self.root / "out", "m.zip")
        kinds = {i.filename: i.compress_type for i in zipfile.ZipFile(zp).infolist()}
        self.assertEqual(kinds["m/photo.JPG"], zipfile.ZIP_STORED)
        self.assertEqual(kinds["m/notes.txt"], zipfile.ZIP_DEFLATED)

    def test_zip_files_takes_only_the_listed_names(self):
        import zipfile
        src = self.make_tree()
        zp, info = packer.zip_files(src, ["proj/sub/b.bin"], self.root / "out", "d.zip")
        self.assertEqual(zipfile.ZipFile(zp).namelist(), ["proj/sub/b.bin"])
        self.assertEqual(info["files"], 1)


class LedgerTests(Base):
    def scan(self, src, tag="t"):
        return ledger.scan_sources(self.root / "ledger", [src], True, tag)

    def test_fingerprint_changes_when_file_changes(self):
        src = self.make_tree()
        first = self.scan(src, "a"); before = first.fingerprint; first.discard()
        again = self.scan(src, "b"); self.assertEqual(before, again.fingerprint); again.discard()
        time.sleep(0.01)
        (src / "a.txt").write_text("hello again")
        later = self.scan(src, "c"); self.assertNotEqual(before, later.fingerprint); later.discard()

    def test_fingerprint_ignores_junk_files(self):
        src = self.make_tree()
        first = self.scan(src, "a"); before = first.fingerprint; first.discard()
        (src / ".DS_Store").write_bytes(b"different junk")
        later = self.scan(src, "b"); self.assertEqual(before, later.fingerprint); later.discard()

    def test_fingerprint_is_the_same_text_older_versions_stored(self):
        """A stored fingerprint of an earlier version must still match, or every job would resend everything once after the update."""
        src = self.make_tree()
        digest = hashlib.sha256()
        for full, arc in packer.walk_files(src, True):
            st = full.stat()
            digest.update(f"{arc}|{st.st_size}|{st.st_mtime_ns}\n".encode())
        s1 = self.scan(src)
        self.assertEqual(s1.fingerprint, digest.hexdigest())
        s1.discard()
        one = self.root / "one.txt"; one.write_text("x")
        st = one.stat()
        s2 = self.scan(one)
        self.assertEqual(s2.fingerprint, hashlib.sha256(f"one.txt|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest())
        s2.discard()

    def test_diff_is_exact_and_commit_moves_the_baseline(self):
        src = self.make_tree()
        s1 = self.scan(src, "a")
        self.assertIsNone(s1.counts())
        self.assertEqual((s1.files, s1.bytes), (2, 5 + 5000))
        s1.commit(100.0, full=True)
        time.sleep(0.01)
        (src / "a.txt").write_text("hello world, changed")
        (src / "new.txt").write_text("new")
        (src / "sub" / "b.bin").unlink()
        s2 = self.scan(src, "b")
        self.assertEqual(s2.diff(), {"counts": {"added": 1, "modified": 1, "removed": 1}, "added": ["proj/new.txt"],
                                      "modified": ["proj/a.txt"], "removed": ["proj/sub/b.bin"]})
        self.assertEqual(sorted(s2.changed_paths()), ["proj/a.txt", "proj/new.txt"])
        self.assertEqual(s2.changed_bytes(), len("hello world, changed") + 3)
        s2.discard()  # not committed: the baseline is still the first picture
        s3 = self.scan(src, "c")
        self.assertEqual(s3.counts(), {"added": 1, "modified": 1, "removed": 1})
        s3.commit(200.0, full=False)
        s4 = self.scan(src, "d")
        self.assertEqual(s4.counts(), {"added": 0, "modified": 0, "removed": 0})
        self.assertEqual((s4.old_meta["time"], s4.old_meta["full_time"]), (200.0, 100.0), "an incremental run keeps the time of the last full one")
        s4.discard()

    def test_long_lists_are_cut_but_counts_are_real(self):
        src = self.make_tree()
        s1 = self.scan(src, "a"); s1.commit(1.0, True)
        for i in range(450):
            (src / f"f{i:04d}.txt").write_text("x")
        s2 = self.scan(src, "b")
        d = s2.diff()
        self.assertEqual(d["counts"]["added"], 450)
        self.assertEqual(len(d["added"]), 400)
        s2.discard()

    def test_old_json_ledger_is_imported_once(self):
        import json
        src = self.make_tree()
        ledger_dir = self.root / "ledger"; ledger_dir.mkdir()
        key = ledger.source_key([src])
        st = (src / "a.txt").stat()
        (ledger_dir / f"{key}.json").write_text(json.dumps({"time": 50.0, "files": {
            "proj/a.txt": [st.st_size, st.st_mtime_ns], "proj/gone.txt": [1, 1]}}))
        s = self.scan(src)
        self.assertEqual(s.counts(), {"added": 1, "modified": 0, "removed": 1})
        self.assertFalse((ledger_dir / f"{key}.json").exists())
        s.discard()

    def test_damaged_ledger_is_dropped_not_fatal(self):
        src = self.make_tree()
        s1 = self.scan(src, "a"); s1.commit(1.0, True)
        (self.root / "ledger" / f"{ledger.source_key([src])}.db").write_bytes(b"this is not a database" * 50)
        s2 = self.scan(src, "b")
        self.assertIsNone(s2.counts(), "treated as a first backup")
        s2.discard()

    def test_two_sources_with_the_same_name_do_not_overwrite_each_other(self):
        a = self.root / "x" / "f.txt"; a.parent.mkdir(); a.write_text("1")
        b = self.root / "y" / "f.txt"; b.parent.mkdir(); b.write_text("22")
        s = ledger.scan_sources(self.root / "ledger", [a, b], True, "t")
        self.assertEqual((s.files, s.bytes), (2, 3))
        s.discard()


class TelegramTests(Base):
    def client(self, **kw):
        return Telegram(TOKEN, CHAT, self.fake.url, sleep=lambda s: None, **kw)

    def test_upload_arrives_intact_with_caption(self):
        f = self.root / "data.bin"; f.write_bytes(os.urandom(300_000))
        seen = []
        self.client().send_document(f, caption="Γειά ✓", progress=lambda d, t: seen.append((d, t)))
        doc = self.fake.documents[0]
        self.assertEqual(doc["sha256"], sha(f))
        self.assertEqual(doc["filename"], "data.bin")
        self.assertEqual(doc["caption"], "Γειά ✓")
        self.assertEqual(doc["chat_id"], CHAT)
        self.assertEqual(seen[-1], (300_000, 300_000))

    def test_greek_filename_survives(self):
        f = self.root / "αρχείο φωτό.txt"; f.write_text("x")
        self.client().send_document(f)
        self.assertEqual(self.fake.documents[0]["filename"], "αρχείο φωτό.txt")

    def test_retry_after_429_then_success(self):
        self.fake.fail_next = [(429, {"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 1}})]
        f = self.root / "a.txt"; f.write_text("x")
        waits = []
        Telegram(TOKEN, CHAT, self.fake.url, sleep=waits.append).send_document(f)
        self.assertEqual(len(self.fake.documents), 1)
        self.assertEqual(waits, [1.0])

    def test_retry_on_500_then_success(self):
        self.fake.fail_next = [(502, {"ok": False, "description": "Bad Gateway"})]
        f = self.root / "a.txt"; f.write_text("x")
        self.client().send_document(f)
        self.assertEqual(len(self.fake.documents), 1)

    def test_wrong_token_is_fatal_and_not_retried(self):
        f = self.root / "a.txt"; f.write_text("x")
        bad = Telegram("999:WRONG", CHAT, self.fake.url, sleep=lambda s: None)
        before = self.fake.requests
        with self.assertRaises(TelegramError) as ctx:
            bad.send_document(f)
        self.assertTrue(ctx.exception.fatal)
        self.assertEqual(self.fake.requests - before, 1)

    def test_chat_not_found_message(self):
        self.fake.fail_next = [(400, {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"})]
        f = self.root / "a.txt"; f.write_text("x")
        with self.assertRaises(TelegramError) as ctx:
            self.client().send_document(f)
        self.assertIn("Εντοπισμός chat", str(ctx.exception))

    def test_token_never_appears_in_network_error(self):
        dead = Telegram(TOKEN, CHAT, "http://127.0.0.1:9", sleep=lambda s: None)
        f = self.root / "a.txt"; f.write_text("x")
        with self.assertRaises(TelegramError) as ctx:
            dead.send_document(f, attempts=2)
        self.assertNotIn("TESTTOKEN", str(ctx.exception))
        self.assertNotIn(TOKEN, str(ctx.exception))

    def test_discover_chats(self):
        self.fake.add_message(777, "hi")
        chats = self.client().discover_chats()
        self.assertEqual(chats, [{"id": 777, "name": "Alex", "type": "private"}])


class EngineTests(Base):
    def run_paths(self, paths, **kw):
        return self.engine.run_task(self._task(paths, **kw))

    def _task(self, paths, zip_together=False, source="drop"):
        from engine import Task
        return Task("paths", source, Path(paths[0]).name, paths=[str(p) for p in paths], zip_together=zip_together)

    def test_plain_file_is_sent_as_is(self):
        f = self.root / "note.txt"; f.write_text("hello")
        result = self.run_paths([f])
        self.assertTrue(result["ok"])
        self.assertEqual(self.fake.documents[0]["filename"], "note.txt")
        self.assertEqual(self.fake.documents[0]["sha256"], sha(f))

    def test_folder_is_zipped_automatically_and_temp_is_cleaned(self):
        src = self.make_tree()
        result = self.run_paths([src])
        self.assertTrue(result["ok"])
        doc = self.fake.documents[0]
        self.assertTrue(doc["filename"].startswith("proj-") and doc["filename"].endswith(".zip"))
        self.assertFalse((self.state / "tmp" / "anything").exists())
        self.assertEqual(list((self.state / "tmp").glob("*")), [])  # nothing left behind

    def test_big_file_is_split_and_caption_has_join_hint_and_sha(self):
        big = self.root / "big.bin"; big.write_bytes(os.urandom(2500))
        self.engine.part_size = 1000
        result = self.run_paths([big])
        self.assertTrue(result["ok"])
        self.assertEqual(result["parts"], 3)
        docs = self.fake.documents
        self.assertEqual([d["filename"] for d in docs], ["big.bin.001", "big.bin.002", "big.bin.003"])
        self.assertIn(sha(big), docs[2]["caption"])
        self.assertEqual(len(self.fake.messages), 1, "one card for the whole backup")
        card = self.fake.messages[0]["text"]
        self.assertIn("✅ big.bin · Backup #1", card)
        self.assertIn("cat big.bin.0* > big.bin", card)
        self.assertIn(sha(big), card)
        self.assertTrue(all(d["silent"] and d["reply_to"] == "1" for d in docs), "parts make no noise and hang under the card")

    def test_zip_together(self):
        a = self.root / "a.txt"; a.write_text("1")
        b = self.root / "b.txt"; b.write_text("2")
        self.run_paths([a, b], zip_together=True)
        self.assertEqual(len(self.fake.documents), 1)
        self.assertTrue(self.fake.documents[0]["filename"].startswith("backup-"))

    def test_several_items_without_zip_together_send_each(self):
        a = self.root / "a.txt"; a.write_text("1")
        b = self.root / "b.txt"; b.write_text("2")
        self.run_paths([a, b])
        self.assertEqual(sorted(d["filename"] for d in self.fake.documents), ["a.txt", "b.txt"])

    def test_missing_path_fails_cleanly_with_history(self):
        result = self.run_paths([self.root / "nope.txt"])
        self.assertFalse(result["ok"])
        self.assertEqual(self.fake.documents, [])
        self.assertFalse(self.engine.status()["history"][0]["ok"])

    def test_wrong_token_fails_and_error_hides_token(self):
        self.store.set_telegram("999:WRONGTOKEN", None, None)
        f = self.root / "a.txt"; f.write_text("x")
        result = self.run_paths([f])
        self.assertFalse(result["ok"])
        self.assertNotIn("WRONGTOKEN", result["summary"])

    def test_not_configured_is_refused_at_submit(self):
        s = Store(self.root / "empty" / "config.json")
        e = Engine(s, self.root / "empty")
        self.assertFalse(e.submit_paths(["/tmp/x"])["ok"])

    def test_job_only_if_changed_skips_second_run(self):
        src = self.make_tree()
        job = self.store.add_job({"name": "proj", "path": str(src), "interval_min": 60, "only_if_changed": True})
        from engine import Task
        r1 = self.engine.run_task(Task("job", "schedule", "proj", job_id=job["id"]))
        self.assertTrue(r1["ok"] and not r1["skipped"])
        r2 = self.engine.run_task(Task("job", "schedule", "proj", job_id=job["id"]))
        self.assertTrue(r2["ok"] and r2["skipped"])
        self.assertEqual(len(self.fake.documents), 1)
        time.sleep(0.01)
        (src / "a.txt").write_text("changed!")
        r3 = self.engine.run_task(Task("job", "schedule", "proj", job_id=job["id"]))
        self.assertFalse(r3["skipped"])
        self.assertEqual(len(self.fake.documents), 2)

    def test_job_without_only_if_changed_always_sends(self):
        src = self.make_tree()
        job = self.store.add_job({"name": "proj", "path": str(src), "interval_min": 60, "only_if_changed": False})
        from engine import Task
        self.engine.run_task(Task("job", "job", "proj", job_id=job["id"]))
        self.engine.run_task(Task("job", "job", "proj", job_id=job["id"]))
        self.assertEqual(len(self.fake.documents), 2)

    def test_failed_job_is_not_marked_as_unchanged_next_time(self):
        src = self.make_tree()
        job = self.store.add_job({"name": "proj", "path": str(src), "interval_min": 60})
        from engine import Task
        self.store.set_telegram("999:WRONG", None, None)
        self.assertFalse(self.engine.run_task(Task("job", "job", "proj", job_id=job["id"]))["ok"])
        self.store.set_telegram(TOKEN, None, None)
        r = self.engine.run_task(Task("job", "job", "proj", job_id=job["id"]))
        self.assertTrue(r["ok"] and not r["skipped"])

    def test_worker_thread_processes_queue_in_order(self):
        a = self.root / "a.txt"; a.write_text("1")
        b = self.root / "b.txt"; b.write_text("2")
        self.engine.start()
        self.engine.submit_paths([str(a)]); self.engine.submit_paths([str(b)])
        deadline = time.time() + 10
        while len(self.fake.documents) < 2 and time.time() < deadline:
            time.sleep(0.05)
        self.engine.stop()
        self.assertEqual([d["filename"] for d in self.fake.documents], ["a.txt", "b.txt"])

    def test_zip_would_not_fit_disk_is_refused(self):
        orig = packer.shutil.disk_usage
        packer.shutil.disk_usage = lambda p: type("U", (), {"free": 10})()
        try:
            src = self.make_tree()
            result = self.run_paths([src])
        finally:
            packer.shutil.disk_usage = orig
        self.assertFalse(result["ok"])
        self.assertIn("Δεν χωράει", result["summary"])


class ChangeNoteTests(Base):
    """The caption says what changed since the last successful backup of the same source."""

    def go(self, src):
        from engine import Task
        before = len(self.fake.documents)
        r = self.engine.run_task(Task("paths", "drop", src.name, paths=[str(src)]))
        self.assertTrue(r["ok"], r)
        return r, self.fake.documents[before:]

    def test_first_backup_then_exact_changes(self):
        src = self.make_tree()
        _, docs = self.go(src)
        self.assertIn("🆕 ΠΡΩΤΟ backup", docs[0]["caption"])
        self.assertIn("Backup #1", docs[0]["caption"])
        self.assertIn("2 αρχεία", docs[0]["caption"])

        self.clock[0] += 3600
        (src / "a.txt").write_text("hello world, changed")       # modified
        (src / "new.txt").write_text("new")                         # added
        (src / "sub" / "b.bin").unlink()                            # removed
        r, docs = self.go(src)
        cap = docs[0]["caption"]
        self.assertIn("Backup #2", cap)
        self.assertIn("Προηγούμενο", cap)
        self.assertIn("➕1 νέα · ✏️1 αλλαγμένα · 🗑1 διαγραμμένα", cap)
        self.assertIn("➕ new.txt", cap)
        self.assertIn("✏️ a.txt", cap)
        self.assertIn("🗑 sub/b.bin", cap)
        self.assertEqual(len(docs), 1, "few changes: no extra list file")
        self.assertIn("➕1 ✏️1 🗑1", r["summary"])

    def test_nothing_changed_says_so(self):
        src = self.make_tree()
        self.go(src)
        _, docs = self.go(src)
        self.assertIn("🟰 Ίδιο με το προηγούμενο", docs[0]["caption"])

    def test_junk_files_do_not_count_as_changes(self):
        src = self.make_tree()
        self.go(src)
        (src / ".DS_Store").write_bytes(b"different junk")
        _, docs = self.go(src)
        self.assertIn("🟰 Ίδιο με το προηγούμενο", docs[0]["caption"])

    def test_failed_upload_does_not_move_the_baseline(self):
        src = self.make_tree()
        self.go(src)
        (src / "later.txt").write_text("x")
        good = self.engine._factory
        class Boom:
            def send_document(self, *a, **k): raise TelegramError("down", fatal=True)
            def send_message(self, *a, **k): pass
        self.engine._factory = lambda: Boom()
        from engine import Task
        r = self.engine.run_task(Task("paths", "drop", src.name, paths=[str(src)]))
        self.assertFalse(r["ok"])
        self.engine._factory = good
        _, docs = self.go(src)
        self.assertIn("➕ later.txt", docs[0]["caption"], "the change must still be reported after the failed attempt")

    def test_many_changes_are_summed_per_folder_and_listed_in_one_file(self):
        src = self.make_tree()
        self.go(src)
        (src / "photos").mkdir(); (src / ".git").mkdir()
        for i in range(60):
            (src / "photos" / f"picture_{i:03d}.txt").write_text(str(i))
        for i in range(450):
            (src / ".git" / f"obj{i:04d}").write_text("x")
        _, docs = self.go(src)
        cap = docs[0]["caption"]
        self.assertLessEqual(len(cap), 1000)
        self.assertIn("➕60 νέα", cap)
        self.assertIn("📁 photos  ➕60", cap)
        self.assertIn("450 τεχνικά αρχεία", cap)
        self.assertNotIn("obj0001", cap)
        self.assertIn("sha256:", cap, "the hash must never be cut off")
        self.assertEqual(len(docs), 2, "the backup and ONE list file")
        self.assertTrue(docs[1]["silent"] and docs[1]["filename"].endswith(".txt"))
        listing = self.fake.payloads[-1].decode("utf-8")
        self.assertIn("photos/picture_059.txt", listing)
        self.assertLess(listing.index("picture_000"), listing.index("obj0000"), "technical files come last")

    def test_split_file_card_is_edited_and_parts_stay_short(self):
        big = self.root / "big.bin"; big.write_bytes(os.urandom(2500))
        self.engine.part_size = 1000
        self.go(big)
        self.clock[0] += 3600
        big.write_bytes(os.urandom(2600))
        _, docs = self.go(big)
        self.assertEqual(len(docs), 3)
        self.assertEqual(len(self.fake.messages), 2, "one card per backup, never one per part")
        card = self.fake.messages[-1]["text"]
        self.assertIn("✅ big.bin · Backup #2", card)
        self.assertIn("✏️ big.bin", card)
        self.assertIn("1 ώρα πριν", card)
        self.assertRegex(docs[0]["caption"], r"^#big_bin_\d{4}_\d{4} · κομμάτι 1/3$")
        self.assertIn("sha256:", docs[2]["caption"])

    def test_a_failed_part_marks_the_card(self):
        big = self.root / "big.bin"; big.write_bytes(os.urandom(2500))
        self.engine.part_size = 1000
        from engine import Task
        real = self.engine._factory
        def flaky():
            tg = real()
            send = tg.send_document
            def once(path, **kw):
                if kw.get("filename", "").endswith(".002"):
                    raise TelegramError("down", fatal=True)
                return send(path, **kw)
            tg.send_document = once
            return tg
        self.engine._factory = flaky
        r = self.engine.run_task(Task("paths", "drop", "big", paths=[str(big)]))
        self.assertFalse(r["ok"])
        card = self.fake.messages[-1]["text"]
        self.assertIn("❌ big.bin", card)
        self.assertIn("1/3", card)
        self.assertIn("ΔΕΝ είναι πλήρες", card)


class IncrementalTests(Base):
    """Jobs with «only the files that changed»: a full backup first, then small zips, and a new full one after a week."""

    def job(self, src, **extra):
        return self.store.add_job({"name": "proj", "path": str(src), "interval_min": 60, **extra})

    def run_job(self, job):
        from engine import Task
        before = len(self.fake.documents)
        r = self.engine.run_task(Task("job", "schedule", "proj", job_id=job["id"]))
        self.assertTrue(r["ok"], r)
        return r, self.fake.documents[before:]

    def zip_names(self, doc_index):
        import io
        import zipfile
        self.assertTrue(self.fake.payloads, "the fake server must keep the files for this test")
        return sorted(zipfile.ZipFile(io.BytesIO(self.fake.payloads[doc_index])).namelist())

    def test_first_full_then_only_changes_then_nothing(self):
        src = self.make_tree()
        job = self.job(src, incremental=True)
        r, docs = self.run_job(job)
        self.assertEqual(self.zip_names(0), ["proj/a.txt", "proj/sub/b.bin"])
        self.assertIn("📦 Πλήρες backup", docs[0]["caption"])
        self.assertNotIn("-changes", docs[0]["filename"])

        self.clock[0] += 3600
        time.sleep(0.01)
        (src / "a.txt").write_text("hello again")
        (src / "new.txt").write_text("n")
        r, docs = self.run_job(job)
        self.assertEqual(self.zip_names(1), ["proj/a.txt", "proj/new.txt"], "the untouched file must not be sent again")
        self.assertTrue(docs[0]["filename"].endswith("-changes.zip"))
        self.assertIn("🧩 Μόνο τα αρχεία που άλλαξαν", docs[0]["caption"])
        self.assertIn("➕1 νέα · ✏️1 αλλαγμένα", docs[0]["caption"])

        self.clock[0] += 3600
        r, docs = self.run_job(job)
        self.assertTrue(r["skipped"])
        self.assertEqual(docs, [])

    def test_only_deletions_send_nothing_but_move_on(self):
        src = self.make_tree()
        job = self.job(src, incremental=True)
        self.run_job(job)
        (src / "sub" / "b.bin").unlink()
        self.clock[0] += 60
        r, docs = self.run_job(job)
        self.assertTrue(r["skipped"] and docs == [])
        r, docs = self.run_job(job)  # the deletion is now part of the picture: plainly unchanged
        self.assertTrue(r["skipped"])

    def test_a_full_backup_comes_again_after_a_week(self):
        import ledger as led
        src = self.make_tree()
        job = self.job(src, incremental=True)
        self.run_job(job)
        self.clock[0] += led.FULL_EVERY + 10
        (src / "a.txt").write_text("changed")
        r, docs = self.run_job(job)
        self.assertNotIn("-changes", docs[0]["filename"])
        self.assertEqual(self.zip_names(1), ["proj/a.txt", "proj/sub/b.bin"])
        self.assertIn("📦 Πλήρες backup", docs[0]["caption"])

    def test_without_the_option_the_whole_folder_is_sent_again(self):
        src = self.make_tree()
        job = self.job(src)
        self.run_job(job)
        time.sleep(0.01)
        (src / "a.txt").write_text("changed")
        self.run_job(job)
        self.assertEqual(self.zip_names(1), ["proj/a.txt", "proj/sub/b.bin"])


class AlreadyBackedUpTests(Base):
    def run_job(self, job):
        from engine import Task
        return self.engine.run_task(Task("job", "schedule", "proj", job_id=job["id"]))

    def test_the_ledger_skips_even_if_the_stored_fingerprint_is_gone(self):
        src = self.make_tree()
        job = self.store.add_job({"name": "proj", "path": str(src), "interval_min": 60})
        self.run_job(job)
        self.store._data["jobs"][0]["last_fingerprint"] = ""   # e.g. the job was edited
        self.assertTrue(self.run_job(job)["skipped"])
        self.assertEqual(len(self.fake.documents), 1)

    def test_a_failed_attempt_after_a_good_backup_does_not_resend_unchanged_files(self):
        src = self.make_tree()
        job = self.store.add_job({"name": "proj", "path": str(src), "interval_min": 60})
        self.run_job(job)
        self.store.mark_run(job["id"], attempt_at=1.0, ok=False, error="network down")
        r = self.run_job(job)
        self.assertTrue(r["ok"] and r["skipped"])
        self.assertEqual(len(self.fake.documents), 1)

    def test_older_version_state_without_a_ledger_still_skips_by_fingerprint(self):
        src = self.make_tree()
        job = self.store.add_job({"name": "proj", "path": str(src), "interval_min": 60})
        self.run_job(job)
        for f in (self.state / "manifests").glob("*"):
            f.unlink()  # as if the ledger never existed
        self.assertTrue(self.run_job(job)["skipped"])
        self.assertEqual(len(self.fake.documents), 1)
        (src / "a.txt").write_text("new content!")
        r = self.run_job(job)
        self.assertFalse(r["skipped"])

    def test_a_new_job_sends_once_even_if_the_folder_was_dropped_before(self):
        src = self.make_tree()
        self.engine.run_task(__import__("engine").Task("paths", "drop", "proj", paths=[str(src)]))
        job = self.store.add_job({"name": "proj", "path": str(src), "interval_min": 60})
        r = self.run_job(job)
        self.assertFalse(r["skipped"])
        self.assertEqual(len(self.fake.documents), 2)

    def test_every_part_is_exactly_its_byte_range(self):
        big = self.root / "big.bin"; data = os.urandom(2500); big.write_bytes(data)
        self.engine.part_size = 1000
        from engine import Task
        self.engine.run_task(Task("paths", "drop", "big", paths=[str(big)]))
        got = [d["sha256"] for d in self.fake.documents]
        want = [hashlib.sha256(data[i:i + 1000]).hexdigest() for i in (0, 1000, 2000)]
        self.assertEqual(got, want)
        self.assertEqual(list((self.state / "tmp").glob("**/*")), [], "no part files are ever written to disk")

    def test_scratch_databases_are_cleaned_after_a_run(self):
        src = self.make_tree()
        job = self.store.add_job({"name": "proj", "path": str(src), "interval_min": 60})
        self.run_job(job)
        self.assertEqual([p.name for p in (self.state / "manifests").glob("*.*.db")], [])


class ParallelTests(Base):
    def big(self, size=6500):
        f = self.root / "big.bin"; f.write_bytes(os.urandom(size))
        self.engine.part_size = 1000
        self.store.set_upload_workers(3)
        return f

    def run_big(self, f):
        from engine import Task
        return self.engine.run_task(Task("paths", "drop", "big", paths=[str(f)]))

    def test_parts_overlap_and_all_arrive_intact(self):
        f = self.big()
        data = f.read_bytes()
        real = self.engine._factory
        lock, active, peak = threading.Lock(), [0], [0]

        def factory():
            tg = real()
            send = tg.send_document

            def slow(path, **kw):
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                time.sleep(0.1)
                try:
                    return send(path, **kw)
                finally:
                    with lock:
                        active[0] -= 1
            tg.send_document = slow
            return tg
        self.engine._factory = factory
        r = self.run_big(f)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["parts"], 7)
        self.assertEqual(peak[0], 3, "never more than the chosen number at once")
        got = {d["filename"]: d["sha256"] for d in self.fake.documents}
        want = {f"big.bin.{i + 1:03d}": hashlib.sha256(data[i * 1000:(i + 1) * 1000]).hexdigest() for i in range(7)}
        self.assertEqual(got, want)
        self.assertTrue(all(s["status"] == "ok" for s in self.engine.status()["last"]["steps"]))

    def test_one_failed_part_stops_the_rest_and_keeps_no_record(self):
        f = self.big()
        real = self.engine._factory

        def factory():
            tg = real()
            send = tg.send_document

            def flaky(path, **kw):
                if kw.get("filename", "").endswith(".002"):
                    raise TelegramError("down", fatal=True)
                time.sleep(0.2)
                return send(path, **kw)
            tg.send_document = flaky
            return tg
        self.engine._factory = factory
        r = self.run_big(f)
        self.assertFalse(r["ok"])
        self.assertLess(len(self.fake.documents), 6, "no new parts start after a failure")
        self.assertIn("ΔΕΝ είναι πλήρες", self.fake.messages[-1]["text"])
        self.assertEqual(list((self.state / "manifests").glob("*.db")), [])
        self.assertEqual([t.name for t in threading.enumerate() if t.name.startswith("upload-")], [])


class UploaderTests(unittest.TestCase):
    def test_too_many_requests_lowers_the_number_of_parallel_uploads(self):
        lock, active, after = threading.Lock(), [0], []
        throttled = [0]

        def send(index, item, check):
            with lock:
                active[0] += 1
                if index >= 4:
                    after.append(active[0])
            time.sleep(0.05)
            if index == 0:
                throttled[0] += 1
            with lock:
                active[0] -= 1
        uploader.send_all(list(range(10)), send, workers=3, pause=0, stop=threading.Event(), throttled=lambda: throttled[0])
        self.assertTrue(after and max(after) <= 2, after)

    def test_time_left_needs_a_few_seconds_then_follows_the_speed(self):
        now = [0.0]
        meter = uploader.Meter(clock=lambda: now[0])
        meter.add(1000)
        now[0] = 1.0
        self.assertIsNone(meter.rate())
        now[0] = 10.0
        meter.add(1000)
        self.assertEqual(meter.rate(), 200.0)

    def test_card_shows_the_estimate(self):
        card = report.Card(name="x", nth=1, when=0, size=10, parts=2, source="s", kind="full", files=1, summary=None)
        self.assertIn("Υπολογίζω", card.text("upload")[0])
        self.assertIn("Απομένουν περίπου 2 λεπτά", card.text("upload", eta=125, speed=2 * 1024 * 1024)[0])
        self.assertNotIn("Απομένουν", card.text("done")[0])


class StorageTests(Base):
    def test_cleanup_keeps_what_the_app_needs(self):
        logs = self.state / "logs"
        for path, size in ((self.state / "tmp" / "old" / "a.zip", 2_000_000), (logs / "launch.log", 2_000_000),
                           (logs / "hang-dump.log", 100), (logs / "backup-drop.log.1", 100), (self.state / "manifests" / "k.db", 100)):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(os.urandom(size))
        self.assertGreaterEqual(storage.data_usage(self.state, logs)["temp"], 2_000_000)
        self.assertTrue(self.engine.cleanup())
        self.assertFalse((self.state / "tmp").exists())
        self.assertEqual((logs / "launch.log").stat().st_size, 0)
        self.assertEqual((logs / "hang-dump.log").stat().st_size, 100, "a small crash log survives the automatic cleanup")
        self.assertTrue((logs / "backup-drop.log.1").exists())
        self.assertTrue(self.engine.cleanup(everything=True))
        self.assertEqual((logs / "hang-dump.log").stat().st_size, 0)
        self.assertFalse((logs / "backup-drop.log.1").exists())
        self.assertTrue((self.state / "manifests" / "k.db").exists())

    def test_nothing_is_deleted_while_a_backup_runs(self):
        (self.state / "tmp").mkdir(parents=True)
        with self.engine._files:
            self.assertFalse(self.engine.cleanup(everything=True))
        self.assertTrue((self.state / "tmp").exists())


class SpeedLimitTests(Base):
    def test_limiter_spaces_the_pieces_at_the_chosen_rate(self):
        now, slept = [100.0], []

        def sleep(seconds):
            slept.append(seconds)
            now[0] += seconds
        limiter = throttle.Limiter(lambda: 1000, clock=lambda: now[0], sleep=sleep)
        for _ in range(4):
            limiter.wait(500)
        self.assertAlmostEqual(now[0] - 100.0, 1.5)  # the first goes at once, then one every half second
        throttle.Limiter(lambda: 0, sleep=sleep).wait(10**9)
        self.assertEqual(len(slept), 3)

    def test_a_limited_upload_arrives_intact_and_takes_its_time(self):
        f = self.root / "slow.bin"
        f.write_bytes(os.urandom(60_000))
        self.store.set_upload_limit(100, False)
        from engine import Task
        started = time.monotonic()
        r = self.engine.run_task(Task("paths", "drop", "slow", paths=[str(f)]))
        self.assertTrue(r["ok"], r)
        self.assertGreater(time.monotonic() - started, 0.35)  # 60 kB at 100 KB/s
        self.assertEqual(self.fake.documents[0]["sha256"], hashlib.sha256(f.read_bytes()).hexdigest())

    def test_night_has_no_limit_and_bad_values_are_refused(self):
        night = time.mktime((2026, 1, 10, 3, 0, 0, 0, 0, -1))
        noon = time.mktime((2026, 1, 10, 12, 0, 0, 0, 0, -1))
        self.store.set_upload_limit(150, True)
        self.engine._clock = lambda: night
        self.assertEqual(self.engine.upload_rate(), 0)
        self.engine._clock = lambda: noon
        self.assertEqual(self.engine.upload_rate(), 150 * 1024)
        with self.assertRaises(ConfigError):
            self.store.set_upload_limit(5, False)


class JoinPartsTests(Base):
    def test_split_then_join_roundtrip_with_progress(self):
        big = self.root / "big.bin"; big.write_bytes(os.urandom(5555))
        parts = cut(big, self.root / "parts", 1000)
        self.assertEqual(len(parts), 6)
        group = packer.group_parts([self.root / "parts"])[0]
        self.assertTrue(group["ok"]); self.assertEqual(group["count"], 6)
        seen = []
        info = packer.join_parts(group["paths"], self.root / "joined.bin", lambda d, t: seen.append((d, t)))
        self.assertEqual((self.root / "joined.bin").read_bytes(), big.read_bytes())
        self.assertEqual(info["sha256"], sha(big))
        self.assertEqual(seen[-1], (5555, 5555))

    def test_gaps_duplicates_and_odd_sizes_are_flagged(self):
        d = self.root / "p"; d.mkdir()
        for n, size in ((1, 100), (2, 100), (4, 100), (5, 40)):
            (d / f"x.zip.{n:03d}").write_bytes(b"a" * size)
        g = packer.group_parts([d])[0]
        self.assertFalse(g["ok"]); self.assertIn("003", g["problems"][0])
        d2 = self.root / "q"; d2.mkdir()
        (d2 / "y.001").write_bytes(b"a" * 100); (d2 / "y.002").write_bytes(b"a" * 60); (d2 / "y.003").write_bytes(b"a" * 100)
        g2 = packer.group_parts([d2])[0]
        self.assertTrue(g2["ok"]); self.assertTrue(g2["warnings"], "a short middle part means an unfinished download")
        a = self.root / "a"; b = self.root / "b"; a.mkdir(); b.mkdir()
        (a / "z.001").write_bytes(b"1"); (b / "z.001").write_bytes(b"1")
        self.assertFalse(packer.group_parts([a, b])[0]["ok"])

    def test_ignores_files_that_are_not_parts(self):
        d = self.root / "n"; d.mkdir()
        (d / "notes.txt").write_text("x"); (d / "photo.jpg").write_bytes(b"x"); (d / "v1.2").write_text("x")
        self.assertEqual(packer.group_parts([d]), [])

    def test_failed_join_removes_its_temp_file(self):
        d = self.root / "f"; d.mkdir()
        p1 = d / "w.001"; p1.write_bytes(b"1" * 10)
        with self.assertRaises(OSError):
            packer.join_parts([p1, d / "w.002"], d / "w")
        self.assertEqual([x.name for x in d.iterdir()], ["w.001"])


class SchedulerTests(Base):
    def setUp(self):
        super().setUp()
        self.src = self.make_tree()
        self.sched = Scheduler(self.engine, self.store, clock=lambda: self.clock[0])

    def job(self, **kw):
        return self.store.add_job({"name": kw.pop("name", "p"), "path": str(self.src), "interval_min": kw.pop("interval_min", 60), **kw})

    def test_new_job_is_due_immediately_then_waits(self):
        j = self.job()
        self.assertEqual(self.sched.tick(), [j["id"]])
        self.assertEqual(self.sched.tick(), [])  # already queued: no duplicate
        # run it (the engine would do this)
        from engine import Task
        self.engine._queue.get_nowait()
        self.engine.run_task(Task("job", "schedule", "p", job_id=j["id"]))
        self.clock[0] += 59 * 60
        self.assertEqual(self.sched.tick(), [])
        self.clock[0] += 2 * 60
        self.assertEqual(self.sched.tick(), [j["id"]])

    def test_manual_only_job_is_never_scheduled(self):
        self.job(interval_min=None)
        self.assertEqual(self.sched.tick(), [])

    def test_disabled_job_is_never_scheduled(self):
        self.job(enabled=False)
        self.assertEqual(self.sched.tick(), [])

    def test_failed_job_retries_after_10_minutes_not_a_full_interval(self):
        j = self.job(interval_min=24 * 60)
        self.store.mark_run(j["id"], attempt_at=self.clock[0], ok=False, error="boom")
        self.clock[0] += 9 * 60
        self.assertEqual(self.sched.tick(), [])
        self.clock[0] += 2 * 60
        self.assertEqual(self.sched.tick(), [j["id"]])

    def test_nothing_runs_when_telegram_not_configured(self):
        self.job()
        s = Store(self.root / "x" / "c.json")
        self.assertEqual(Scheduler(Engine(s, self.root / "x"), s).tick(), [])


class CommandTests(Base):
    def setUp(self):
        super().setUp()
        self.src = self.make_tree()
        self.job = self.store.add_job({"name": "Φωτό", "path": str(self.src), "interval_min": None})
        self.cmd = Commander(self.engine, self.store)

    def msg(self, text, chat=555):
        return {"chat": {"id": chat}, "text": text}

    def test_message_from_other_chat_is_ignored_completely(self):
        self.assertIsNone(self.cmd.handle(self.msg("/backup", chat=999)))
        self.assertEqual(self.engine._queue.qsize(), 0)

    def test_backup_by_name_is_case_insensitive_and_queues(self):
        self.assertIn("Ξεκινάω", self.cmd.handle(self.msg("/backup φωτό")))
        self.assertEqual(self.engine._queue.qsize(), 1)

    def test_backup_all(self):
        self.cmd.handle(self.msg("/backup"))
        self.assertEqual(self.engine._queue.qsize(), 1)

    def test_unknown_job_lists_available(self):
        reply = self.cmd.handle(self.msg("/backup nope"))
        self.assertIn("Φωτό", reply)
        self.assertEqual(self.engine._queue.qsize(), 0)

    def test_command_with_bot_suffix(self):
        self.assertIn("Ξεκινάω", self.cmd.handle(self.msg("/backup@test_bot Φωτό")))

    def test_list_and_status_and_plain_text(self):
        self.assertIn("Φωτό", self.cmd.handle(self.msg("/list")))
        self.assertIn("Αδρανές", self.cmd.handle(self.msg("/status")))
        self.assertIsNone(self.cmd.handle(self.msg("hello there")))

    def test_listener_skips_old_commands_and_obeys_new_one(self):
        self.fake.add_message(555, "/backup")      # arrived while the app was closed
        listener = CommandListener(self.store, self.cmd, poll_seconds=0)
        listener.start()
        time.sleep(1.0)
        self.assertEqual(self.engine._queue.qsize(), 0, "old command must be skipped")
        self.fake.add_message(555, "/backup")
        deadline = time.time() + 8
        while self.engine._queue.qsize() == 0 and time.time() < deadline:
            time.sleep(0.1)
        listener.stop()
        self.assertEqual(self.engine._queue.qsize(), 1)
        self.assertTrue(any("Ξεκινάω" in m["text"] for m in self.fake.messages))

    def test_notify_finished_only_for_commands(self):
        from engine import Task
        listener = CommandListener(self.store, self.cmd)
        listener._factory = lambda: Telegram(TOKEN, CHAT, self.fake.url, sleep=lambda s: None)
        listener.notify_finished(Task("job", "schedule", "x"), {"ok": True, "bytes": 1, "summary": ""})
        self.assertEqual(self.fake.messages, [])
        listener.notify_finished(Task("job", "command", "x"), {"ok": True, "bytes": 1, "summary": ""})
        self.assertEqual(len(self.fake.messages), 1)


class ConfigTests(Base):
    def test_public_view_never_contains_token(self):
        public = self.store.public_telegram()
        self.assertNotIn("TESTTOKEN", str(public))
        self.assertTrue(public["has_token"])

    def test_config_file_is_private(self):
        mode = (self.state / "config.json").stat().st_mode & 0o777
        if os.name != "nt":  # Windows has no POSIX permission bits
            self.assertEqual(mode, 0o600)

    def test_empty_token_keeps_saved_one(self):
        self.store.set_telegram("", "777", None)
        self.assertEqual(self.store.telegram()["token"], TOKEN)
        self.assertEqual(self.store.telegram()["chat_id"], "777")

    def test_bad_token_and_chat_rejected(self):
        with self.assertRaises(ConfigError):
            self.store.set_telegram("not a token", None, None)
        with self.assertRaises(ConfigError):
            self.store.set_telegram(None, "abc def", None)

    def test_corrupt_file_is_moved_aside(self):
        p = self.root / "bad" / "config.json"; p.parent.mkdir()
        p.write_text("{ not json")
        s = Store(p)
        self.assertFalse(s.is_configured())
        self.assertTrue(list(p.parent.glob("config.json.corrupt-*")))

    def test_job_validation(self):
        src = self.make_tree()
        self.store.add_job({"name": "A", "path": str(src), "interval_min": 5})
        with self.assertRaises(ConfigError):
            self.store.add_job({"name": "a", "path": str(src)})              # same name, different case
        with self.assertRaises(ConfigError):
            self.store.add_job({"name": "B", "path": "relative/path"})
        with self.assertRaises(ConfigError):
            self.store.add_job({"name": "C", "path": str(self.root / "missing")})
        with self.assertRaises(ConfigError):
            self.store.add_job({"name": "D", "path": str(src), "interval_min": "abc"})
        with self.assertRaises(ConfigError):
            self.store.add_job({"name": "E", "path": str(src), "interval_min": -3})

    def test_update_and_delete_job(self):
        src = self.make_tree()
        j = self.store.add_job({"name": "A", "path": str(src), "interval_min": 5})
        j2 = self.store.update_job(j["id"], {"interval_min": 30, "enabled": False})
        self.assertEqual((j2["interval_min"], j2["enabled"]), (30, False))
        self.assertTrue(self.store.delete_job(j["id"]))
        self.assertEqual(self.store.jobs(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
