"""The heart of the app: one worker takes backup tasks from a queue, one at a time.

  drop / "Run now" / schedule / Telegram command  ->  queue  ->  worker:
      walk once (ledger) -> nothing new? stop -> zip (folder, or only the changed files) -> upload each 49 MiB part -> ledger -> history

The window only reads `status()`: a snapshot with the running task, its steps and the history.
"""
from __future__ import annotations

import gc
import json
import logging
import queue
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

import ledger
import packer
from config import Store
from telegram_client import Telegram, TelegramError

log = logging.getLogger("backupdrop")

CAPTION_BUDGET = 1000  # Telegram allows 1024 characters in a caption; the client cuts at 1000
SOURCES = {"drop": "Drag & drop", "job": "Χειροκίνητα", "schedule": "Πρόγραμμα", "command": "Εντολή Telegram"}


class Task:
    def __init__(self, kind: str, source: str, label: str, paths: Optional[list[str]] = None, job_id: str = "", zip_together: bool = False):
        self.id = uuid.uuid4().hex[:8]
        self.kind = kind  # "paths" or "job"
        self.source = source
        self.label = label
        self.paths = paths or []
        self.job_id = job_id
        self.zip_together = zip_together


class RunLog:
    """The steps of the running task, in the shape the window's timeline needs."""

    def __init__(self, task: Task):
        self.task = task
        self.started = time.time()
        self.steps: list[dict] = []
        self.percent = 0.0
        self._lock = threading.Lock()

    def step(self, title: str, detail: str = "", status: str = "run") -> dict:
        with self._lock:
            for earlier in self.steps:
                if earlier["status"] == "run":
                    earlier["status"] = "ok"
            entry = {"id": len(self.steps) + 1, "title": title, "detail": detail, "status": status}
            self.steps.append(entry)
            return entry

    def update(self, entry: dict, detail: Optional[str] = None, status: Optional[str] = None) -> None:
        with self._lock:
            if detail is not None:
                entry["detail"] = detail
            if status is not None:
                entry["status"] = status

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "id": self.task.id, "label": self.task.label, "source": SOURCES.get(self.task.source, self.task.source),
                "started": self.started, "percent": round(self.percent, 1), "steps": [dict(s) for s in self.steps],
            }


class Engine:
    def __init__(self, store: Store, state_dir: Path, *, part_size: int = packer.MAX_PART, pause_between_parts: float = 1.1,
                 telegram_factory: Optional[Callable[[], Telegram]] = None, clock: Callable[[], float] = time.time):
        self.store = store
        self.state_dir = Path(state_dir)
        self.tmp_root = self.state_dir / "tmp"
        self.history_path = self.state_dir / "history.json"
        self.manifest_dir = self.state_dir / "manifests"  # the ledger: what each source looked like at its last successful backup
        self.part_size = part_size
        self.pause = pause_between_parts
        self._clock = clock
        self._factory = telegram_factory or self._default_factory
        self._queue: "queue.Queue[Task]" = queue.Queue()
        self._pending_jobs: set[str] = set()
        self._lock = threading.Lock()
        self._current: Optional[RunLog] = None
        self._last_finished: Optional[dict] = None
        self._history: list[dict] = self._load_history()
        self._stop = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self.on_finish: Optional[Callable[[Task, dict], None]] = None

    # ---------- life ----------
    def start(self) -> None:
        self._clean_old_temp()
        self._worker = threading.Thread(target=self._loop, name="backup-worker", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()

    def _clean_old_temp(self) -> None:
        # Leftovers of a crash or a force-quit. Only our own tmp folder is touched.
        if self.tmp_root.exists():
            shutil.rmtree(self.tmp_root, ignore_errors=True)
        ledger.clean_scratch(self.manifest_dir)

    def _default_factory(self) -> Telegram:
        tg = self.store.telegram()
        return Telegram(tg["token"], tg["chat_id"], self.store.settings().get("api_base"))

    # ---------- history ----------
    def _load_history(self) -> list[dict]:
        try:
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save_history(self) -> None:
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            self.history_path.write_text(json.dumps(self._history[-100:], ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    # ---------- submitting work ----------
    def submit_paths(self, paths: list[str], zip_together: bool = False, source: str = "drop") -> dict:
        clean = [str(Path(p)) for p in paths if p]
        if not clean:
            return {"ok": False, "error": "Δεν επέλεξες τίποτα."}
        if not self.store.is_configured():
            return {"ok": False, "error": "Το Telegram δεν έχει ρυθμιστεί ακόμα (tab Ρυθμίσεις)."}
        label = Path(clean[0]).name if len(clean) == 1 else f"{len(clean)} στοιχεία"
        self._queue.put(Task("paths", source, label, paths=clean, zip_together=zip_together))
        return {"ok": True, "queued": self._queue.qsize()}

    def submit_job(self, job_id: str, source: str = "job") -> dict:
        job = self.store.get_job(job_id)
        if not job:
            return {"ok": False, "error": "Δεν βρέθηκε αυτό το backup."}
        if not self.store.is_configured():
            return {"ok": False, "error": "Το Telegram δεν έχει ρυθμιστεί ακόμα (tab Ρυθμίσεις)."}
        with self._lock:
            if job_id in self._pending_jobs:
                return {"ok": True, "queued": self._queue.qsize(), "duplicate": True}
            self._pending_jobs.add(job_id)
        self._queue.put(Task("job", source, job["name"], job_id=job_id))
        return {"ok": True, "queued": self._queue.qsize()}

    def is_job_pending(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._pending_jobs

    # ---------- reading state ----------
    def status(self) -> dict:
        with self._lock:
            current = self._current.snapshot() if self._current else None
            return {
                "busy": current is not None,
                "current": current,
                "queued": self._queue.qsize(),
                "last": self._last_finished,
                "history": list(reversed(self._history[-12:])),
                "pending_jobs": sorted(self._pending_jobs),
            }

    # ---------- the worker ----------
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                task = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.run_task(task)
            except Exception:  # the worker must never die: a bug in one task must not stop all later backups
                log.exception("task crashed")

    def run_task(self, task: Task) -> dict:
        run = RunLog(task)
        with self._lock:
            self._current = run
        result = {"ok": False, "skipped": False, "summary": "", "bytes": 0, "parts": 0}
        fingerprint: Optional[str] = None
        work_dir = self.tmp_root / task.id
        try:
            if task.kind == "job":
                result, fingerprint = self._run_job(task, run, work_dir)
            else:
                result = self._run_paths(task, run, [Path(p) for p in task.paths], work_dir)
        except (packer.PackError, TelegramError) as error:
            message = self._scrub(error)
            self._fail(run, message)
            result = {"ok": False, "skipped": False, "summary": message, "bytes": 0, "parts": 0}
        except OSError as error:
            message = f"Σφάλμα αρχείου: {self._scrub(error)}"
            self._fail(run, message)
            result = {"ok": False, "skipped": False, "summary": message, "bytes": 0, "parts": 0}
        except Exception as error:  # unexpected: still tell the user, and keep the log
            log.exception("unexpected error in %s", task.label)
            message = f"Απρόβλεπτο σφάλμα: {self._scrub(error)}"
            self._fail(run, message)
            result = {"ok": False, "skipped": False, "summary": message, "bytes": 0, "parts": 0}
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)  # the temporary zip and parts never stay on disk
            if task.kind == "job":
                self.store.mark_run(task.job_id, attempt_at=self._clock(), ok=result["ok"], error="" if result["ok"] else result["summary"],
                                    fingerprint=fingerprint if result["ok"] else None)
            entry = {
                "id": task.id, "time": self._clock(), "label": task.label, "source": SOURCES.get(task.source, task.source),
                "ok": result["ok"], "skipped": result["skipped"], "summary": result["summary"], "bytes": result["bytes"], "parts": result["parts"],
            }
            with self._lock:
                self._history.append(entry)
                self._last_finished = {**entry, "steps": run.snapshot()["steps"]}
                self._current = None
                self._pending_jobs.discard(task.job_id)
            self._save_history()
            log.info("%s | %s | %s", task.label, "OK" if result["ok"] else "FAILED", result["summary"])
            gc.collect()  # a big folder leaves many small objects behind; give the memory back before the next task
        if self.on_finish:
            try:
                self.on_finish(task, result)
            except Exception:
                log.exception("on_finish failed")
        return result

    def _scrub(self, error: object) -> str:
        tg = self.store.telegram()
        text = str(error)
        token = tg.get("token", "")
        if token:
            text = text.replace(token, "***")
        return text

    def _fail(self, run: RunLog, message: str) -> None:
        with run._lock:
            for step in run.steps:
                if step["status"] == "run":
                    step["status"] = "failed"
                    step["detail"] = message
                    return
        run.step("Σφάλμα", message, "failed")

    # ---------- job ----------
    def _run_job(self, task: Task, run: RunLog, work_dir: Path) -> tuple[dict, Optional[str]]:
        job = self.store.get_job(task.job_id)
        if not job:
            raise packer.PackError("Το backup διαγράφηκε.")
        path = Path(job["path"])
        check = run.step("Έλεγχος", str(path))
        if not path.exists():
            raise packer.PackError(f"Δεν βρέθηκε το «{path}». (Είναι συνδεδεμένος ο δίσκος;)")
        skip_junk = bool(self.store.settings().get("skip_junk", True))
        scan = ledger.scan_sources(self.manifest_dir, [path], skip_junk, task.id)  # the one and only walk of this run
        try:
            counts = scan.counts()
            now = self._clock()
            first_run = not job.get("last_ok_at")  # a new job always sends once, even if the same folder was dropped earlier
            if counts is not None:
                unchanged = not first_run and not any(counts.values())  # the ledger is the truth: it records what really went to Telegram
            else:  # no ledger (first run, or an older version): the stored fingerprint is the next best proof
                unchanged = bool(job.get("last_ok") and job.get("last_fingerprint") == scan.fingerprint)
            if unchanged and job.get("only_if_changed"):
                if counts is None:
                    scan.commit(now, full=True)  # remember it, so the next change is measured against this picture
                run.update(check, "Δεν άλλαξε τίποτα από το τελευταίο backup", "skipped")
                return {"ok": True, "skipped": True, "summary": "Καμία αλλαγή, δεν στάλθηκε τίποτα.", "bytes": 0, "parts": 0}, scan.fingerprint

            delta = bool(job.get("incremental")) and not first_run and path.is_dir() and scan.old_meta is not None \
                and now - float(scan.old_meta.get("full_time") or 0) < ledger.FULL_EVERY
            if delta and counts["added"] + counts["modified"] == 0:
                scan.commit(now, full=False)  # only deletions: nothing to upload, but the picture moves on
                run.update(check, f"Μόνο διαγραφές ({counts['removed']}): δεν υπάρχει τίποτα νέο να σταλεί", "skipped")
                return {"ok": True, "skipped": True, "summary": f"Καμία νέα αλλαγή (🗑{counts['removed']}), δεν στάλθηκε τίποτα.", "bytes": 0, "parts": 0}, scan.fingerprint

            if delta:
                run.update(check, f"Μόνο αλλαγές: ➕{counts['added']} ✏️{counts['modified']}", "ok")
            else:
                run.update(check, "Βρέθηκαν αλλαγές" if counts is not None else "Πρώτο backup", "ok")
            result = self._run_paths(task, run, [path], work_dir, name_hint=job["name"], scans=[scan], delta=delta,
                                     incremental=bool(job.get("incremental")))
            return result, scan.fingerprint
        finally:
            scan.discard()  # no-op after a commit; after a failure it throws the scratch picture away

    # ---------- paths ----------
    def _run_paths(self, task: Task, run: RunLog, paths: list[Path], work_dir: Path, name_hint: str = "",
                   scans: Optional[list] = None, delta: bool = False, incremental: bool = False) -> dict:
        skip_junk = bool(self.store.settings().get("skip_junk", True))
        tg = self._factory()
        missing = [p for p in paths if not p.exists()]
        # What do we send? Folders are zipped; plain files go as they are; "one zip for all" zips everything together.
        together = task.zip_together and len(paths) > 1
        groups = [list(paths)] if together else [[p] for p in paths]
        made: list = []
        try:
            if missing:
                raise packer.PackError(f"Δεν βρέθηκε: {missing[0]}")
            if scans is None:  # a drop: walk each group once, BEFORE zipping (what changes meanwhile is simply sent again next time)
                scans = made
                for number, group in enumerate(groups):
                    made.append(ledger.scan_sources(self.manifest_dir, group, skip_junk, f"{task.id}-{number}"))
            return self._upload_groups(tg, task, run, groups, scans, work_dir, name_hint, skip_junk, delta, incremental)
        finally:
            for scan in made:
                scan.discard()
            close = getattr(tg, "close", None)
            if close:
                close()

    def _upload_groups(self, tg, task: Task, run: RunLog, groups: list, scans: list, work_dir: Path, name_hint: str,
                       skip_junk: bool, delta: bool, incremental: bool) -> dict:
        to_send: list = []  # (file, display name, the walk it was made from)
        stamp = packer.stamp(self._clock())
        for group, scan in zip(groups, scans):
            if len(group) > 1:
                step = run.step("Zip", f"{len(group)} στοιχεία")
                packer.check_free_space(work_dir, scan.bytes)
                zip_path, info = packer.zip_paths(group, work_dir, f"backup-{stamp}.zip", skip_junk, lambda t, s=step: run.update(s, t))
                run.update(step, self._zip_detail(zip_path, info), "ok")
                to_send.append((zip_path, zip_path.name, scan))
                continue
            item = group[0]
            if item.is_dir():
                step = run.step("Zip", item.name + (" (μόνο αλλαγές)" if delta else ""))
                base = (name_hint or item.name).replace("/", "-")

                def progress(text: str, s=step) -> None:
                    run.update(s, text)

                if delta:
                    packer.check_free_space(work_dir, scan.changed_bytes())
                    zip_path, info = packer.zip_files(item, scan.changed_paths(), work_dir, f"{base}-{stamp}-changes.zip", progress)
                else:
                    packer.check_free_space(work_dir, scan.bytes)
                    zip_path, info = packer.zip_paths([item], work_dir, f"{base}-{stamp}.zip", skip_junk, progress)
                run.update(step, self._zip_detail(zip_path, info), "ok")
                to_send.append((zip_path, zip_path.name, scan))
            else:
                to_send.append((item, item.name, scan))

        sent_bytes = parts_total = 0
        grand_total = sum(f.stat().st_size for f, _, _ in to_send) or 1  # all bytes of this task, for the overall percent
        change_totals = {"added": 0, "modified": 0, "removed": 0}
        last_request = 0.0
        for file, display, scan in to_send:
            info = self._describe(scan, delta, incremental)
            size = file.stat().st_size
            digest = packer.sha256_file(file) if size else ""
            parts = packer.plan_parts(file, self.part_size)  # byte ranges of the file itself: no second copy on disk
            if len(parts) > 1:
                run.step("Μέρη", f"{display}: {len(parts)} μέρη (όριο Telegram 50 MB)", "ok")
            for number, part in enumerate(parts, start=1):
                title = f"Αποστολή {display}" + (f" ({number}/{len(parts)})" if len(parts) > 1 else "")
                step = run.step(title, "0%")
                caption, complete = self._caption(display, size, digest, number, len(parts), task, info)
                if number == 1:
                    info["caption_complete"] = complete

                def progress(done: int, total: int, step=step, already=sent_bytes) -> None:
                    percent = (done / total * 100) if total else 100
                    run.update(step, f"{int(percent)}% · {packer.human(done)} / {packer.human(total)}")
                    run.percent = min(99.0, (already + done) / grand_total * 100)

                wait = self.pause - (time.monotonic() - last_request)  # Telegram limits how fast a bot can write into one chat;
                if last_request and wait > 0:                         # a long upload has already used up this time
                    time.sleep(wait)
                tg.send_document(part.path, caption=caption, filename=part.name, progress=progress, offset=part.offset, length=part.length)
                last_request = time.monotonic()
                sent_bytes += part.length
                run.update(step, f"{packer.human(part.length)} ✓", "ok")
                parts_total += 1
            self._finish_changes(tg, display, scan, info, change_totals, full=not delta)
        run.percent = 100.0
        names = ", ".join(d for _, d, _ in to_send[:2]) + (f" και {len(to_send) - 2} ακόμα" if len(to_send) > 2 else "")
        summary = f"Στάλθηκαν {parts_total} αρχεία ({packer.human(sent_bytes)}): {names}"
        if any(change_totals.values()):
            summary += f" · ➕{change_totals['added']} ✏️{change_totals['modified']} 🗑{change_totals['removed']}"
        return {"ok": True, "skipped": False, "summary": summary, "bytes": sent_bytes, "parts": parts_total}

    @staticmethod
    def _zip_detail(zip_path: Path, info: dict) -> str:
        text = f"{info['files']} αρχεία → {packer.human(zip_path.stat().st_size)}"
        if info["skipped"]:
            text += f" · παραλείφθηκαν {info['skipped']} (δεν διαβάζονται: {', '.join(info['skipped_names'][:3])})"
        return text

    # ---------- what changed since the last backup ----------
    def _describe(self, scan, delta: bool, incremental: bool) -> dict:
        """The picture of the change for captions. Never fails the backup: without it there is simply no change list."""
        info = {"ok": False, "diff": None, "header": "", "mode": ""}
        try:
            info["diff"] = scan.diff()
            info["header"] = packer.change_header(info["diff"], scan.since, scan.files)
            if incremental:
                if delta:
                    full_at = time.strftime("%d/%m %H:%M", time.localtime(float(scan.old_meta.get("full_time") or 0)))
                    info["mode"] = f"🧩 Μόνο αλλαγές (incremental) · βάση: πλήρες backup {full_at}"
                else:
                    info["mode"] = "📦 Πλήρες backup (βάση για τις επόμενες αλλαγές)"
            info["ok"] = True
        except Exception:
            log.exception("could not work out what changed")
        return info

    def _finish_changes(self, tg, display: str, scan, info: dict, totals: dict, full: bool) -> None:
        """After ALL parts of one item are sent: remember its picture for next time, and send the full list if the caption could not hold it."""
        d = info["diff"] if info["ok"] else None
        if d:
            for key in totals:
                totals[key] += d["counts"][key]
            lines = packer.change_lines(d)
            if lines and not info.get("caption_complete", True):
                self._send_full_list(tg, display, info["header"], lines, sum(d["counts"].values()))
        try:
            scan.commit(self._clock(), full=full)
        except Exception:
            log.exception("could not save the picture of %s", display)

    @staticmethod
    def _send_full_list(tg, display: str, header: str, lines: list, total: int) -> None:
        """Telegram messages hold ~4000 characters: split, and stop after 3 messages."""
        chunks, current = [], f"{display}\n{header}"
        for line in lines:
            if len(current) + 1 + len(line) > 3800:
                chunks.append(current)
                current = f"{display} (συνέχεια)"
            current += "\n" + line
        chunks.append(current)
        if len(chunks) > 3 or total > len(lines):
            chunks = chunks[:3]
            chunks[-1] += "\n… (η λίστα κόπηκε, πολλές αλλαγές)"
        for text in chunks:
            try:
                tg.send_message(text)
            except TelegramError:
                log.warning("full change list not sent")
                return

    @staticmethod
    def _caption(display: str, size: int, digest: str, number: int, total: int, task: Task, info: Optional[dict] = None) -> tuple:
        """The caption of one Telegram file (max 1000 characters). The change list sits on the first part; sha256 stays last."""
        lines = [f"{display}", f"{packer.human(size)} · {time.strftime('%d/%m/%Y %H:%M')} · {SOURCES.get(task.source, task.source)}"]
        if total > 1:
            lines.append(f"Μέρος {number}/{total}")
            if number == 1:
                lines.append(f"Ένωση: cat {display}.0* > {display}")
        tail = [f"sha256: {digest}"] if digest and number == total else []
        complete = True
        if info and info["ok"] and number == 1:
            if info.get("mode"):
                lines.append(info["mode"])
            budget = CAPTION_BUDGET - len("\n".join(lines + tail)) - 1
            block, complete = packer.fit_changes(info["header"], info["diff"], max(budget, 0))
            lines.append(block)
        return "\n".join(lines + tail), complete


class Scheduler:
    """Every few seconds: which automatic backups are due? Machine asleep for hours = it runs once when it wakes up."""

    RETRY_AFTER_FAIL_MIN = 10

    def __init__(self, engine: Engine, store: Store, clock: Callable[[], float] = time.time, period: float = 15.0):
        self.engine = engine
        self.store = store
        self._clock = clock
        self.period = period
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="backup-scheduler", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self.period):
            try:
                self.tick()
            except Exception:
                log.exception("scheduler tick failed")

    def next_run(self, job: dict) -> Optional[float]:
        """Timestamp of the next automatic run, or None for «only on command» / disabled jobs."""
        interval = job.get("interval_min")
        if not job.get("enabled") or not interval:
            return None
        last = job.get("last_attempt") or 0.0
        if not last:
            return 0.0  # never ran: due now
        wait = interval if job.get("last_ok") else min(interval, self.RETRY_AFTER_FAIL_MIN)
        return last + wait * 60

    def tick(self) -> list[str]:
        now = self._clock()
        started = []
        if not self.store.is_configured():
            return started
        for job in self.store.jobs():
            due = self.next_run(job)
            if due is not None and due <= now and not self.engine.is_job_pending(job["id"]):
                if self.engine.submit_job(job["id"], "schedule").get("ok"):
                    started.append(job["id"])
        return started
