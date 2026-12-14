"""Telegram commands: write to your bot and it starts a backup.

    /backup            run every automatic backup now
    /backup <name>     run one of them
    /list              show them
    /status            what is running now
    /help

Safety: ONLY messages from the configured chat are obeyed. Messages from anyone else are ignored without an answer.
Old messages that waited while the app was closed are skipped, so a forgotten "/backup" never fires by surprise.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

import packer
from config import Store
from engine import Engine, Task
from telegram_client import Telegram, TelegramError

log = logging.getLogger("backupdrop")

HELP = (
    "Backup Drop\n"
    "/backup — όλα τα αυτόματα backups τώρα\n"
    "/backup όνομα — ένα συγκεκριμένο\n"
    "/list — λίστα\n"
    "/status — τι τρέχει"
)


class Commander:
    """Turns one Telegram message into an action and a reply. No network inside: easy to test."""

    def __init__(self, engine: Engine, store: Store):
        self.engine = engine
        self.store = store

    def handle(self, message: dict) -> Optional[str]:
        chat_id = str((message.get("chat") or {}).get("id", ""))
        if chat_id != str(self.store.telegram().get("chat_id", "")).strip():
            return None  # not our chat: no reaction at all
        text = (message.get("text") or "").strip()
        if not text.startswith("/"):
            return None
        head, _, rest = text.partition(" ")
        command = head.split("@")[0].lower()
        rest = rest.strip()
        if command in ("/start", "/help"):
            return HELP
        if command == "/list":
            jobs = self.store.jobs()
            if not jobs:
                return "Δεν υπάρχουν αυτόματα backups ακόμα."
            return "\n".join(f"• {j['name']} — {self._every(j)}" + ("" if j["enabled"] else " (σταματημένο)") for j in jobs)
        if command == "/status":
            state = self.engine.status()
            if state["busy"]:
                cur = state["current"]
                return f"Τρέχει: {cur['label']} ({int(cur['percent'])}%). Σε ουρά: {state['queued']}."
            last = state["last"]
            if not last:
                return "Αδρανές. Δεν έχει γίνει backup ακόμα."
            return f"Αδρανές. Τελευταίο: {last['label']} — {'OK' if last['ok'] else 'ΑΠΕΤΥΧΕ'} ({time.strftime('%d/%m %H:%M', time.localtime(last['time']))})."
        if command == "/backup":
            return self._backup(rest)
        return "Δεν ξέρω αυτή την εντολή.\n" + HELP

    @staticmethod
    def _every(job: dict) -> str:
        minutes = job.get("interval_min")
        if not minutes:
            return "μόνο με εντολή"
        if minutes < 60:
            return f"κάθε {minutes} λεπτά"
        if minutes % 1440 == 0:
            days = minutes // 1440
            return "κάθε μέρα" if days == 1 else f"κάθε {days} μέρες"
        if minutes % 60 == 0:
            hours = minutes // 60
            return "κάθε ώρα" if hours == 1 else f"κάθε {hours} ώρες"
        return f"κάθε {minutes} λεπτά"

    def _backup(self, name: str) -> str:
        jobs = self.store.jobs()
        if not jobs:
            return "Δεν υπάρχουν αυτόματα backups. Φτιάξε ένα στο app (tab Αυτόματα)."
        if name:
            job = self.store.find_job_by_name(name)
            if not job:
                return f"Δεν βρήκα backup «{name}». Έχεις: " + ", ".join(j["name"] for j in jobs)
            selected = [job]
        else:
            selected = jobs
        started = []
        for job in selected:
            result = self.engine.submit_job(job["id"], "command")
            if result.get("ok"):
                started.append(job["name"])
        return "Ξεκινάω: " + ", ".join(started) if started else "Δεν μπόρεσα να ξεκινήσω."


class CommandListener:
    """Long-polls getUpdates in a background thread and passes each message to the Commander."""

    def __init__(self, store: Store, commander: Commander, telegram_factory: Optional[Callable[[], Telegram]] = None, poll_seconds: int = 25):
        self.store = store
        self.commander = commander
        self._factory = telegram_factory or self._default_factory
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()
        self.active = False
        self.error = ""

    def _default_factory(self) -> Telegram:
        tg = self.store.telegram()
        return Telegram(tg["token"], tg["chat_id"], self.store.settings().get("api_base"))

    def start(self) -> None:
        threading.Thread(target=self._loop, name="telegram-commands", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict:
        tg = self.store.telegram()
        return {"enabled": bool(tg.get("commands_enabled")), "active": self.active, "error": self.error}

    def notify_finished(self, task: Task, result: dict) -> None:
        """A backup that was asked for by command answers in the same chat (the schedule stays silent)."""
        if task.source != "command":
            return
        try:
            tg = self._factory()
            if result.get("skipped"):
                tg.send_message(f"⏭ {task.label}: καμία αλλαγή, δεν χρειάστηκε backup.")
            elif result["ok"]:
                tg.send_message(f"✅ {task.label}: έτοιμο ({packer.human(result['bytes'])}).")
            else:
                tg.send_message(f"❌ {task.label}: απέτυχε. {result['summary']}")
        except TelegramError as error:
            log.warning("could not answer in Telegram: %s", error)

    def _loop(self) -> None:
        offset: Optional[int] = None
        while not self._stop.is_set():
            tg_cfg = self.store.telegram()
            if not (tg_cfg.get("commands_enabled") and self.store.is_configured()):
                self.active = False
                offset = None  # when it is switched on again, start from "now" again
                self._stop.wait(3)
                continue
            try:
                tg = self._factory()
                if offset is None:
                    # Skip everything that arrived while we were not listening.
                    pending = tg.get_updates(offset=-1, timeout=0)
                    offset = (pending[-1]["update_id"] + 1) if pending else 0
                for update in tg.get_updates(offset=offset, timeout=self.poll_seconds):
                    offset = update["update_id"] + 1
                    reply = self.commander.handle(update.get("message") or {})
                    if reply:
                        try:
                            tg.send_message(reply)
                        except TelegramError as error:
                            log.warning("reply failed: %s", error)
                self.active = True
                self.error = ""
                self._stop.wait(0.2)  # Telegram normally holds the request open; this only guards against a tight loop
            except TelegramError as error:
                self.active = False
                if error.code == 409:
                    self.error = "Άλλη εφαρμογή διαβάζει τα μηνύματα αυτού του bot (409). Κλείσε την ή απενεργοποίησε τις εντολές."
                else:
                    self.error = str(error)
                self._stop.wait(10)
            except Exception:
                log.exception("command listener crashed, retrying")
                self.active = False
                self._stop.wait(10)
