"""How much disk the app uses, and the cleanup of what is safe to delete.

Never touched: the settings (with the token), the history, and the ledger in manifests/ (deleting it would make every
folder upload again in full). Files you chose to back up or to join are yours and are not counted.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import ledger

AUTO_LOG_LIMIT = 1_000_000  # the automatic cleanup keeps small crash logs: they are what explains a problem
UNBOUNDED_LOGS = ("launch.log", "hang-dump.log")  # backup-drop.log rotates on its own


def size_of(path: Path) -> int:
    """Bytes taken on disk by a file or a folder. Links are not followed; anything unreadable counts as zero."""
    total = 0
    pending = [os.fspath(path)]
    while pending:
        current = pending.pop()
        try:
            info = os.lstat(current)
            total += info.st_blocks * 512 if hasattr(info, "st_blocks") else info.st_size
            if os.path.isdir(current) and not os.path.islink(current):
                with os.scandir(current) as entries:
                    pending.extend(entry.path for entry in entries)
        except OSError:
            continue
    return total


def data_usage(state_dir: Path, log_dir: Path) -> dict:
    """The parts that change while the app works."""
    temp = size_of(state_dir / "tmp")
    records = size_of(state_dir / "manifests")
    return {"temp": temp, "records": records, "logs": size_of(log_dir),
            "other": max(0, size_of(state_dir) - temp - records)}


def clean(state_dir: Path, log_dir: Path, *, everything: bool) -> None:
    """Call only while no backup runs. `everything` is the button: it also empties old logs of any size."""
    shutil.rmtree(state_dir / "tmp", ignore_errors=True)
    ledger.clean_scratch(state_dir / "manifests")
    for name in UNBOUNDED_LOGS:
        path = log_dir / name
        try:
            if path.stat().st_size > (0 if everything else AUTO_LOG_LIMIT):
                os.truncate(path, 0)
        except OSError:
            pass
    if everything:
        for old in log_dir.glob("backup-drop.log.*"):
            try:
                old.unlink()
            except OSError:
                pass
