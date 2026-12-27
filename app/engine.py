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
import report
import storage
import throttle
import uploader
from config import Store
from telegram_client import Telegram, TelegramError

log = logging.getLogger("backupdrop")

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
        self.eta: Optional[float] = None    # seconds left, None while unknown
        self.speed: Optional[float] = None  # bytes per second
        self.uploading = False
        self._lock = threading.Lock()

    def step(self, title: str, detail: str = "", status: str = "run", parallel: bool = False) -> dict:
        with self._lock:
            for earlier in self.steps:
                if earlier["status"] == "run" and not parallel:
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
                "started": self.started, "percent": round(self.percent, 1),
                "uploading": self.uploading, "eta": self.eta, "speed": self.speed, "steps": [dict(s) for s in self.steps],
            }


class Engine:
    def __init__(self, store: Store, state_dir: Path, *, log_dir: Optional[Path] = None, part_size: int = packer.MAX_PART, pause_between_parts: float = 1.1,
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
        self._files = threading.Lock()
        self.limiter = throttle.Limiter(self.upload_rate)
        self.log_dir = Path(log_dir) if log_dir else self.state_dir / "logs"
        self._stop = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self.on_finish: Optional[Callable[[Task, dict], None]] = None

    # ---------- speed ----------
    def upload_rate(self) -> int:
        """Bytes per second allowed right now, 0 = no limit."""
        kbs, night_unlimited = self.store.upload_limit()
        if night_unlimited and time.localtime(self._clock()).tm_hour in throttle.NIGHT:
            return 0
        return kbs * 1024

    # ---------- disk ----------
    def cleanup(self, everything: bool = False) -> bool:
        """Delete temporary files. False (nothing done) while a backup is running, because it needs them."""
        if not self._files.acquire(blocking=False):
            return False
        try:
            storage.clean(self.state_dir, self.log_dir, everything=everything)
            return True
        finally:
            self._files.release()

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
        with self._files:  # the cleanup must not delete the zip of a running backup
            result = self._run_task(task)
        if self._queue.empty():  # everything is uploaded: tidy up without being asked
            try:
                self.cleanup()
            except Exception:
                log.exception("automatic cleanup failed")
        return result

    def _run_task(self, task: Task) -> dict:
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
            running = [step for step in run.steps if step["status"] == "run"]
            if running:  # several parts may have been going up at once
                for step in running:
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
                    scan.commit(now, full=True, sent=False)  # remember it, so the next change is measured against this picture
                run.update(check, "Δεν άλλαξε τίποτα από το τελευταίο backup", "skipped")
                return {"ok": True, "skipped": True, "summary": "Καμία αλλαγή, δεν στάλθηκε τίποτα.", "bytes": 0, "parts": 0}, scan.fingerprint

            delta = bool(job.get("incremental")) and not first_run and path.is_dir() and scan.old_meta is not None \
                and now - float(scan.old_meta.get("full_time") or 0) < ledger.FULL_EVERY
            if delta and counts["added"] + counts["modified"] == 0:
                scan.commit(now, full=False, sent=False)  # only deletions: nothing to upload, but the picture moves on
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
        tg.limiter = self.limiter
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
        meter = uploader.Meter()
        run.uploading = True
        for (file, display, scan), group in zip(to_send, groups):
            size = file.stat().st_size
            digest = packer.sha256_file(file) if size else ""
            parts = packer.plan_parts(file, self.part_size)  # byte ranges of the file itself: no second copy on disk
            workers = 1 if self.upload_rate() else min(self.store.upload_workers(), len(parts))  # a limit is not worth splitting
            if len(parts) > 1:
                run.step("Μέρη", f"{display}: {len(parts)} μέρη (όριο Telegram 50 MB), {workers} μαζί", "ok")
            strip_root = len(group) == 1 and group[0].is_dir()
            name = name_hint or (group[0].name if len(group) == 1 else f"{len(group)} στοιχεία")
            card = self._card(task, scan, name, len(parts), size, digest, display, delta, strip_root)
            started = time.monotonic()
            header = None
            if len(parts) > 1:  # one card for the whole backup; it is edited as the parts go up
                header = self._quietly(lambda: tg.send_message(card.text("upload")[0]))
            complete, first_message = True, header
            if len(parts) == 1:  # a single file carries the whole card: one message, nothing else
                single_caption, complete = card.text("done", limit=report.CAPTION_LIMIT)
            progress_by_part = [0] * len(parts)
            steps: dict = {}
            finished: list = []
            last_edit = time.monotonic()

            def send(index: int, part, check, card=card, parts=parts, header=header, progress_by_part=progress_by_part, steps=steps):
                number = index + 1
                title = f"Αποστολή {card.file_name}" + (f" ({number}/{len(parts)})" if len(parts) > 1 else "")
                step = steps[index] = run.step(title, "0%", parallel=True)

                def progress(done: int, total: int) -> None:
                    check()
                    meter.add(done - progress_by_part[index])
                    progress_by_part[index] = done
                    run.update(step, f"{int(done / total * 100) if total else 100}% · {packer.human(done)} / {packer.human(total)}")

                alone = len(parts) == 1
                return tg.send_document(part.path, caption=single_caption if alone else card.part_caption(number), filename=part.name,
                                        progress=progress, offset=part.offset, length=part.length, silent=not alone, reply_to=header)

            def estimate(before=sent_bytes, progress_by_part=progress_by_part) -> None:
                done = before + sum(progress_by_part)
                run.percent = min(99.0, done / grand_total * 100)
                run.speed = meter.rate()
                run.eta = (grand_total - done) / run.speed if run.speed else None

            def edit_card(card=card, header=header, finished=finished) -> None:
                nonlocal last_edit
                last_edit = time.monotonic()
                self._quietly(lambda: tg.edit_message(header, card.text("upload", done=len(finished), eta=run.eta, speed=run.speed)[0]))

            def tick(header=header) -> None:
                estimate()
                if header and time.monotonic() - last_edit >= 30:
                    edit_card()

            def on_done(index: int, result, parts=parts, header=header, steps=steps, finished=finished,
                        progress_by_part=progress_by_part) -> None:
                nonlocal first_message, parts_total
                meter.add(parts[index].length - progress_by_part[index])
                progress_by_part[index] = parts[index].length
                run.update(steps[index], f"{packer.human(parts[index].length)} ✓", "ok")
                finished.append(index)
                parts_total += 1
                if first_message is None and isinstance(result, dict):
                    first_message = result.get("message_id")
                estimate()
                if header and len(finished) < len(parts) and time.monotonic() - last_edit >= 5:
                    edit_card()

            try:
                uploader.send_all(parts, send, workers=workers, pause=self.pause, stop=self._stop,
                                  throttled=lambda: getattr(tg, "throttled", 0), on_done=on_done, tick=tick)
            except Exception as error:
                reason = "Το app έκλεισε." if isinstance(error, uploader.Aborted) else self._scrub(error)
                if header:
                    self._quietly(lambda: tg.edit_message(header, card.text("failed", done=len(finished), error=reason)[0]))
                if isinstance(error, uploader.Aborted):
                    raise packer.PackError(reason) from None
                raise
            sent_bytes += size
            if header:
                text, complete = card.text("done", elapsed=time.monotonic() - started)
                self._quietly(lambda: tg.edit_message(header, text))
            if not complete:
                self._send_full_list(tg, card, scan, work_dir, strip_root, first_message)
            if scan.counts():
                for key in change_totals:
                    change_totals[key] += scan.counts()[key]
            try:
                scan.commit(self._clock(), full=not delta)  # only now: every part is up
            except Exception:
                log.exception("could not save the picture of %s", display)
        run.percent, run.uploading, run.eta, run.speed = 100.0, False, None, None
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

    # ---------- the messages ----------
    def _card(self, task: Task, scan, name: str, parts: int, size: int, digest: str, display: str, delta: bool,
              strip_root: bool) -> "report.Card":
        """Never fails the backup: without the change list the card just has no «what changed» part."""
        meta = scan.old_meta or {}
        summary = None
        try:
            if scan.has_old:
                summary = report.summarize(scan.changes(), strip_root)
        except Exception:
            log.exception("could not work out what changed")
        return report.Card(
            name=name, nth=scan.next_number, when=self._clock(), size=size, parts=parts,
            source=SOURCES.get(task.source, task.source), kind="changes" if delta else "full", files=scan.files, summary=summary,
            previous=float(meta.get("sent_time") or meta.get("time") or 0) or None,
            base=float(meta.get("full_time") or 0) or None, digest=digest, file_name=display)

    def _send_full_list(self, tg, card, scan, work_dir: Path, strip_root: bool, reply_to) -> None:
        """One silent .txt with every changed file, instead of walls of text in the chat."""
        def send() -> None:
            work_dir.mkdir(parents=True, exist_ok=True)
            slug = card.tag.lstrip("#")
            target = report.write_full_list(work_dir / f"allages-{slug}.txt", f"{card.name} · Backup #{card.nth}",
                                            scan.changes, strip_root)
            tg.send_document(target, caption=f"{card.tag} · 📄 όλα τα αρχεία που άλλαξαν", silent=True, reply_to=reply_to)
        self._quietly(send)

    @staticmethod
    def _quietly(action):
        """The messages are a convenience: a failure there must never fail the backup itself."""
        try:
            return action()
        except Exception as error:
            log.warning("Telegram message not sent or updated: %s", type(error).__name__)
            return None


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
