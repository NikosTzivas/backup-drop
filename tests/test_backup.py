import hashlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app"))
sys.path.insert(0, str(HERE))

import packer  # noqa: E402
from commands import Commander, CommandListener  # noqa: E402
from config import ConfigError, Store  # noqa: E402
from engine import Engine, Scheduler  # noqa: E402
from fake_telegram import TOKEN, FakeTelegram  # noqa: E402
from telegram_client import Telegram, TelegramError  # noqa: E402

CHAT = "555"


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

    def test_split_and_join_is_identical(self):
        big = self.root / "big.bin"
        big.write_bytes(os.urandom(2500))
        parts = packer.split_file(big, self.root / "parts", part_size=1000)
        self.assertEqual([p.name for p in parts], ["big.bin.001", "big.bin.002", "big.bin.003"])
        self.assertTrue(all(p.stat().st_size <= 1000 for p in parts))
        joined = b"".join(p.read_bytes() for p in parts)
        self.assertEqual(hashlib.sha256(joined).hexdigest(), sha(big))

    def test_split_small_file_is_untouched(self):
        small = self.root / "s.txt"; small.write_text("x")
        self.assertEqual(packer.split_file(small, self.root / "p", 1000), [small])

    def test_split_exact_multiple_has_no_empty_part(self):
        f = self.root / "e.bin"; f.write_bytes(b"a" * 2000)
        self.assertEqual(len(packer.split_file(f, self.root / "p", 1000)), 2)

    def test_fingerprint_changes_when_file_changes(self):
        src = self.make_tree()
        before = packer.fingerprint(src)
        self.assertEqual(before, packer.fingerprint(src))
        time.sleep(0.01)
        (src / "a.txt").write_text("hello again")
        self.assertNotEqual(before, packer.fingerprint(src))

    def test_fingerprint_ignores_junk_files(self):
        src = self.make_tree()
        before = packer.fingerprint(src)
        (src / ".DS_Store").write_bytes(b"different junk")
        self.assertEqual(before, packer.fingerprint(src))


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
        self.assertIn("cat big.bin.0* > big.bin", docs[0]["caption"])
        self.assertIn(sha(big), docs[2]["caption"])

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
        self.assertIn("🆕 Πρώτο backup", docs[0]["caption"])
        self.assertIn("2 αρχεία", docs[0]["caption"])

        self.clock[0] += 3600
        (src / "a.txt").write_text("hello world, changed")       # modified
        (src / "new.txt").write_text("new")                         # added
        (src / "sub" / "b.bin").unlink()                            # removed
        r, docs = self.go(src)
        cap = docs[0]["caption"]
        self.assertIn("➕1 ✏️1 🗑1", cap)
        self.assertIn("➕ proj/new.txt", cap)
        self.assertIn("✏️ proj/a.txt", cap)
        self.assertIn("🗑 proj/sub/b.bin", cap)
        self.assertIn("➕1 ✏️1 🗑1", r["summary"])

    def test_nothing_changed_says_so(self):
        src = self.make_tree()
        self.go(src)
        _, docs = self.go(src)
        self.assertIn("✅ Καμία αλλαγή", docs[0]["caption"])

    def test_junk_files_do_not_count_as_changes(self):
        src = self.make_tree()
        self.go(src)
        (src / ".DS_Store").write_bytes(b"different junk")
        _, docs = self.go(src)
        self.assertIn("✅ Καμία αλλαγή", docs[0]["caption"])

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
        self.assertIn("➕ proj/later.txt", docs[0]["caption"], "the change must still be reported after the failed attempt")

    def test_long_lists_fit_the_caption_and_the_rest_comes_as_a_message(self):
        src = self.make_tree()
        self.go(src)
        for i in range(60):
            (src / f"a_rather_long_file_name_number_{i:03d}.txt").write_text(str(i))
        before = len(self.fake.messages)
        _, docs = self.go(src)
        cap = docs[0]["caption"]
        self.assertLessEqual(len(cap), 1000)
        self.assertIn("➕60 ✏️0 🗑0", cap)
        self.assertIn("όλη η λίστα στο επόμενο μήνυμα", cap)
        self.assertIn("sha256:", cap, "the hash must never be cut off")
        full = "\n".join(m["text"] for m in self.fake.messages[before:])
        for i in range(60):
            self.assertIn(f"a_rather_long_file_name_number_{i:03d}.txt", full)

    def test_split_file_puts_changes_on_part_one_and_hash_on_last(self):
        big = self.root / "big.bin"; big.write_bytes(os.urandom(2500))
        self.engine.part_size = 1000
        self.go(big)
        self.clock[0] += 60
        big.write_bytes(os.urandom(2600))
        _, docs = self.go(big)
        self.assertEqual(len(docs), 3)
        self.assertIn("✏️ big.bin", docs[0]["caption"])
        self.assertIn("cat big.bin.0* > big.bin", docs[0]["caption"])
        self.assertNotIn("Από το προηγούμενο", docs[1]["caption"])
        self.assertIn("sha256:", docs[2]["caption"])

    def test_diff_helpers(self):
        old = {"a": [1, 1], "b": [2, 2], "c": [3, 3]}
        new = {"a": [1, 1], "b": [2, 9], "d": [4, 4]}
        self.assertEqual(packer.diff(old, new), {"added": ["d"], "modified": ["b"], "removed": ["c"]})

    def test_too_many_files_means_no_change_list_but_backup_still_works(self):
        src = self.make_tree()
        old = packer.MANIFEST_LIMIT
        packer.MANIFEST_LIMIT = 1
        self.addCleanup(lambda: setattr(packer, "MANIFEST_LIMIT", old))
        orig = packer.manifest
        packer.manifest = lambda paths, skip_junk=True, limit=1: orig(paths, skip_junk, limit)
        self.addCleanup(lambda: setattr(packer, "manifest", orig))
        _, docs = self.go(src)
        self.assertNotIn("Πρώτο backup", docs[0]["caption"])


class JoinPartsTests(Base):
    def test_split_then_join_roundtrip_with_progress(self):
        big = self.root / "big.bin"; big.write_bytes(os.urandom(5555))
        parts = packer.split_file(big, self.root / "parts", 1000)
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
