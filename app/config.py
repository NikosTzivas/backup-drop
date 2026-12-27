"""Settings and automatic jobs, stored as ONE json file.

The file holds the Telegram bot token, so it is written with mode 600 (only you can read it).
The token is never sent to the window: the UI only gets "has_token" and the last 4 characters.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

APP_NAME = "Backup Drop"
VERSION = "0.1.0"
DEFAULT_API_BASE = "https://api.telegram.org"


def default_state_dir() -> Path:
    env = os.environ.get("BACKUPDROP_STATE_DIR")
    if env:
        return Path(env)
    if sys.platform.startswith("win"):  # %APPDATA%\\BackupDrop
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "BackupDrop"
    if sys.platform.startswith("linux"):  # XDG: ~/.local/share/BackupDrop
        return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "BackupDrop"
    return Path.home() / "Library" / "Application Support" / "BackupDrop"


def default_log_dir() -> Path:
    env = os.environ.get("BACKUPDROP_LOG_DIR")
    if env:
        return Path(env)
    if sys.platform.startswith("win"):  # %LOCALAPPDATA%\\BackupDrop\\Logs
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "BackupDrop" / "Logs"
    if sys.platform.startswith("linux"):  # XDG: ~/.local/state/BackupDrop/logs
        return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "BackupDrop" / "logs"
    return Path.home() / "Library" / "Logs" / "BackupDrop"


DEFAULTS: dict[str, Any] = {
    "telegram": {"token": "", "chat_id": "", "commands_enabled": True},
    "settings": {"skip_junk": True, "api_base": DEFAULT_API_BASE, "keep_running": False, "upload_workers": 3,
                 "upload_limit_kbs": 0, "night_unlimited": False},
    "jobs": [],
}


class ConfigError(ValueError):
    """A value the user typed is not acceptable. The message is shown in the window (Greek)."""


def _merge(base: dict, extra: dict) -> dict:
    """Take only the keys we know from `extra`, so an old or hand-edited file can never break the app."""
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _merge(out[key], value)
        elif key in out and key != "jobs":
            out[key] = value
        elif key == "jobs" and isinstance(value, list):
            out["jobs"] = [j for j in value if isinstance(j, dict) and j.get("id") and j.get("path")]
    return out


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data = self._load()

    # ---------- file ----------
    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("not an object")
            return _merge(DEFAULTS, raw)
        except FileNotFoundError:
            return copy.deepcopy(DEFAULTS)
        except (ValueError, OSError):
            # A damaged file is moved aside (never deleted) and we start clean.
            try:
                self.path.rename(self.path.with_name(f"{self.path.name}.corrupt-{int(time.time())}"))
            except OSError:
                pass
            return copy.deepcopy(DEFAULTS)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".config-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, ensure_ascii=False, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)  # atomic: a crash can never leave half a file
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    # ---------- telegram ----------
    def telegram(self) -> dict:
        with self._lock:
            return dict(self._data["telegram"])

    def settings(self) -> dict:
        with self._lock:
            return dict(self._data["settings"])

    def keep_running(self) -> bool:
        with self._lock:
            return bool(self._data["settings"].get("keep_running", False))

    def set_keep_running(self, value: bool) -> None:
        with self._lock:
            self._data["settings"]["keep_running"] = bool(value)
            self._save()

    def upload_workers(self) -> int:
        """How many parts of a big file are uploaded at the same time (1 to 4)."""
        with self._lock:
            try:
                return max(1, min(4, int(self._data["settings"].get("upload_workers", 3))))
            except (TypeError, ValueError):
                return 3

    def set_upload_workers(self, value) -> None:
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ConfigError("Ο αριθμός των παράλληλων uploads πρέπει να είναι από 1 έως 4.")
        if not 1 <= number <= 4:
            raise ConfigError("Ο αριθμός των παράλληλων uploads πρέπει να είναι από 1 έως 4.")
        with self._lock:
            self._data["settings"]["upload_workers"] = number
            self._save()

    def upload_limit(self) -> tuple:
        """(KB per second, 0 = no limit; whether the limit is off at night)."""
        with self._lock:
            settings = self._data["settings"]
            try:
                kbs = max(0, int(settings.get("upload_limit_kbs", 0)))
            except (TypeError, ValueError):
                kbs = 0
            return kbs, bool(settings.get("night_unlimited", False))

    def set_upload_limit(self, kbs, night_unlimited) -> None:
        try:
            number = int(kbs)
        except (TypeError, ValueError):
            raise ConfigError("Το όριο πρέπει να είναι αριθμός σε KB/s.")
        if number != 0 and not 20 <= number <= 100000:
            raise ConfigError("Το όριο πρέπει να είναι 0 (χωρίς όριο) ή από 20 KB/s και πάνω.")
        with self._lock:
            self._data["settings"]["upload_limit_kbs"] = number
            self._data["settings"]["night_unlimited"] = bool(night_unlimited)
            self._save()

    def public_telegram(self) -> dict:
        """What the window may see: never the token itself."""
        with self._lock:
            tg = self._data["telegram"]
            token = tg.get("token", "")
            return {
                "has_token": bool(token),
                "token_hint": f"••••{token[-4:]}" if len(token) >= 8 else ("••••" if token else ""),
                "chat_id": str(tg.get("chat_id", "")),
                "commands_enabled": bool(tg.get("commands_enabled", True)),
            }

    def is_configured(self) -> bool:
        with self._lock:
            tg = self._data["telegram"]
            return bool(tg.get("token") and str(tg.get("chat_id", "")).strip())

    def set_telegram(self, token: Optional[str], chat_id: Optional[str], commands_enabled: Optional[bool]) -> None:
        with self._lock:
            tg = self._data["telegram"]
            if token is not None and token.strip():  # an empty field means "keep the saved token"
                token = token.strip()
                if ":" not in token or " " in token:
                    raise ConfigError("Το token δεν μοιάζει σωστό. Έχει τη μορφή 123456789:AAH… (το δίνει το @BotFather).")
                tg["token"] = token
            if chat_id is not None:
                chat_id = str(chat_id).strip()
                if chat_id and not chat_id.lstrip("-").isdigit() and not chat_id.startswith("@"):
                    raise ConfigError("Το Chat ID είναι αριθμός (π.χ. 123456789) ή @όνομα καναλιού.")
                tg["chat_id"] = chat_id
            if commands_enabled is not None:
                tg["commands_enabled"] = bool(commands_enabled)
            self._save()

    # ---------- jobs ----------
    def jobs(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._data["jobs"])

    def get_job(self, job_id: str) -> Optional[dict]:
        with self._lock:
            for job in self._data["jobs"]:
                if job["id"] == job_id:
                    return copy.deepcopy(job)
        return None

    def find_job_by_name(self, name: str) -> Optional[dict]:
        wanted = name.strip().casefold()
        with self._lock:
            for job in self._data["jobs"]:
                if job["name"].casefold() == wanted:
                    return copy.deepcopy(job)
        return None

    def _clean_job(self, raw: dict, existing_id: Optional[str]) -> dict:
        name = str(raw.get("name", "")).strip()
        if not name:
            raise ConfigError("Δώσε ένα όνομα στο backup.")
        if len(name) > 60:
            raise ConfigError("Το όνομα είναι πολύ μεγάλο (έως 60 χαρακτήρες).")
        for other in self._data["jobs"]:
            if other["id"] != existing_id and other["name"].casefold() == name.casefold():
                raise ConfigError(f"Υπάρχει ήδη backup με όνομα «{name}».")
        path_text = str(raw.get("path", "")).strip()
        if not path_text:
            raise ConfigError("Δώσε το path του αρχείου ή του φακέλου.")
        path = Path(os.path.expanduser(path_text))
        if not path.is_absolute():
            raise ConfigError("Το path πρέπει να είναι πλήρες (να ξεκινά από / ή ~).")
        if not path.exists():
            raise ConfigError(f"Δεν υπάρχει: {path}")
        interval = raw.get("interval_min")
        if interval in (None, "", 0):
            interval = None
        else:
            try:
                interval = int(interval)
            except (TypeError, ValueError):
                raise ConfigError("Το διάστημα πρέπει να είναι αριθμός λεπτών.")
            if interval < 1 or interval > 60 * 24 * 365:
                raise ConfigError("Το διάστημα πρέπει να είναι από 1 λεπτό έως 1 χρόνο.")
        return {
            "name": name,
            "path": str(path),
            "interval_min": interval,
            "enabled": bool(raw.get("enabled", True)),
            "only_if_changed": bool(raw.get("only_if_changed", True)),
            "incremental": bool(raw.get("incremental", False)),
        }

    def add_job(self, raw: dict) -> dict:
        with self._lock:
            fields = self._clean_job(raw, None)
            job = {
                "id": uuid.uuid4().hex[:10],
                **fields,
                "last_attempt": 0.0,
                "last_ok": None,
                "last_ok_at": 0.0,
                "last_error": "",
                "last_fingerprint": "",
            }
            self._data["jobs"].append(job)
            self._save()
            return copy.deepcopy(job)

    def update_job(self, job_id: str, raw: dict) -> dict:
        with self._lock:
            for job in self._data["jobs"]:
                if job["id"] == job_id:
                    merged = {**job, **{k: v for k, v in raw.items() if k in ("name", "path", "interval_min", "enabled", "only_if_changed", "incremental")}}
                    fields = self._clean_job(merged, job_id)
                    if fields["path"] != job["path"]:
                        job["last_fingerprint"] = ""  # a new path: the old "nothing changed" answer no longer applies
                    job.update(fields)
                    self._save()
                    return copy.deepcopy(job)
        raise ConfigError("Δεν βρέθηκε αυτό το backup.")

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            before = len(self._data["jobs"])
            self._data["jobs"] = [j for j in self._data["jobs"] if j["id"] != job_id]
            if len(self._data["jobs"]) != before:
                self._save()
                return True
            return False

    def mark_run(self, job_id: str, *, attempt_at: float, ok: bool, error: str = "", fingerprint: Optional[str] = None) -> None:
        with self._lock:
            for job in self._data["jobs"]:
                if job["id"] == job_id:
                    job["last_attempt"] = attempt_at
                    job["last_ok"] = ok
                    job["last_error"] = "" if ok else error[:300]
                    if ok:
                        job["last_ok_at"] = attempt_at
                        if fingerprint is not None:
                            job["last_fingerprint"] = fingerprint
                    self._save()
                    return
