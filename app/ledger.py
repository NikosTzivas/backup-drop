"""The ledger: what each source looked like at its last good backup, so nothing is sent twice.

For every source (a folder, a file, or a set of dropped items) there is one small SQLite file:

    files(path, size, mtime)    one row per file, the name is the one used inside the zip
    meta(k, v)                  time of the last good backup, time of the last full one, counts

A run does ONE walk of the source. While walking it writes the picture of "now" into a scratch database and feeds the same
numbers into the fingerprint, the byte count and the file count. The difference to the ledger (added / modified / removed)
is then a SQL query, so the lists never have to live in memory, however many files the folder has. Only after every part was
uploaded does `commit()` turn the scratch database into the new ledger. A failed run leaves the old ledger untouched.

Older versions kept this as a JSON file per source; such a file is imported once on first use.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Iterable, Iterator, Optional

import packer

log = logging.getLogger("backupdrop")

BATCH = 5000
FULL_EVERY = 7 * 24 * 3600  # incremental jobs send a whole backup again after a week, so a restore never needs a long chain

_SCHEMA = """
PRAGMA journal_mode=OFF;
PRAGMA synchronous=OFF;
PRAGMA cache_size=-4096;
CREATE TABLE files(path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE meta(k TEXT PRIMARY KEY, v REAL);
"""

_ADDED = "FROM main.files n WHERE NOT EXISTS (SELECT 1 FROM old.files o WHERE o.path = n.path)"
_MODIFIED = "FROM main.files n JOIN old.files o ON o.path = n.path WHERE n.size != o.size OR n.mtime != o.mtime"
_REMOVED = "FROM old.files o WHERE NOT EXISTS (SELECT 1 FROM main.files n WHERE n.path = o.path)"


def source_key(sources: Iterable) -> str:
    return hashlib.sha1("\n".join(sorted(str(Path(p).resolve()) for p in sources)).encode()).hexdigest()[:20]


def clean_scratch(ledger_dir: Path) -> None:
    """Scratch databases (key.<task>.db) left behind by a crash. The real ledgers are key.db."""
    if ledger_dir.is_dir():
        for leftover in list(ledger_dir.glob("*.*.db")) + list(ledger_dir.glob("*.import")):
            leftover.unlink(missing_ok=True)


def _create(path: Path) -> sqlite3.Connection:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.executescript(_SCHEMA)
    return db


def _import_legacy(ledger_dir: Path, key: str, db_path: Path) -> None:
    """The JSON ledger of earlier versions becomes a database, once."""
    legacy = ledger_dir / f"{key}.json"
    if db_path.exists() or not legacy.exists():
        return
    try:
        data = json.loads(legacy.read_text(encoding="utf-8"))
        files = data["files"]
        when = float(data.get("time", 0))
        if not isinstance(files, dict):
            raise ValueError("files is not a dict")
    except (OSError, ValueError, KeyError, TypeError):
        legacy.unlink(missing_ok=True)
        return
    tmp = ledger_dir / f"{key}.import"
    db = _create(tmp)
    try:
        batch = []
        for name, value in files.items():
            batch.append((name, int(value[0]), int(value[1])))
            if len(batch) >= BATCH:
                db.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?)", batch)
                batch.clear()
        db.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?)", batch)
        db.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", [("time", when), ("full_time", when), ("files", len(files))])
        db.commit()
    finally:
        db.close()
    os.replace(tmp, db_path)
    legacy.unlink(missing_ok=True)


class Scan:
    """The result of one walk, plus the comparison with the ledger of the last good backup."""

    def __init__(self, db: sqlite3.Connection, scratch: Path, ledger: Path, has_old: bool, old_meta: Optional[dict],
                 fingerprint: str, files: int, total_bytes: int):
        self._db = db
        self._scratch = scratch
        self._ledger = ledger
        self.has_old = has_old
        self.old_meta = old_meta          # {"time", "full_time", "files"} of the last good backup, or None
        self.fingerprint = fingerprint    # only meaningful for a single source (same value older versions stored)
        self.files = files
        self.bytes = total_bytes
        self._counts: Optional[dict] = None
        self._closed = False

    # ---- what changed ----
    def counts(self) -> Optional[dict]:
        """{"added", "modified", "removed"} compared with the last good backup, or None if there was none."""
        if not self.has_old:
            return None
        if self._counts is None:
            self._counts = {
                "added": self._db.execute(f"SELECT COUNT(*) {_ADDED}").fetchone()[0],
                "modified": self._db.execute(f"SELECT COUNT(*) {_MODIFIED}").fetchone()[0],
                "removed": self._db.execute(f"SELECT COUNT(*) {_REMOVED}").fetchone()[0],
            }
        return self._counts

    def diff(self, limit: int = 400) -> Optional[dict]:
        """Names of the changes (each list cut at `limit`) plus the real totals under "counts". None if there was no backup before."""
        counts = self.counts()
        if counts is None:
            return None
        out: dict = {"counts": dict(counts)}
        for kind, sql, column in (("added", _ADDED, "n.path"), ("modified", _MODIFIED, "n.path"), ("removed", _REMOVED, "o.path")):
            out[kind] = [row[0] for row in self._db.execute(f"SELECT {column} {sql} ORDER BY {column} LIMIT ?", (limit,))] if counts[kind] else []
        return out

    def changed_paths(self) -> Iterator[str]:
        """Every added or modified name, streamed (this is the file list of an incremental zip)."""
        for sql in (_ADDED, _MODIFIED):
            for row in self._db.execute(f"SELECT n.path {sql}"):
                yield row[0]

    def changed_bytes(self) -> int:
        total = 0
        for sql in (_ADDED, _MODIFIED):
            total += self._db.execute(f"SELECT COALESCE(SUM(n.size), 0) {sql}").fetchone()[0]
        return total

    def changes(self) -> Iterator[tuple]:
        """Every change as (kind, name), streamed and in name order per kind. Nothing if there was no backup before."""
        if not self.has_old:
            return
        for kind, sql, column in (("added", _ADDED, "n.path"), ("modified", _MODIFIED, "n.path"), ("removed", _REMOVED, "o.path")):
            for row in self._db.execute(f"SELECT {column} {sql} ORDER BY {column}"):
                yield kind, row[0]

    @property
    def next_number(self) -> int:
        """Which backup of this source is the one about to be sent (counted from when the app started counting)."""
        return int((self.old_meta or {}).get("count") or 0) + 1

    # ---- ending ----
    def commit(self, when: float, full: bool, sent: bool = True) -> None:
        """The upload is complete: this picture becomes the ledger. `sent=False`: nothing went to Telegram, do not count it."""
        if self._closed:
            return
        full_time = when if (full or not self.old_meta) else float(self.old_meta.get("full_time") or when)
        count = self.next_number if sent else self.next_number - 1
        sent_at = when if sent else float((self.old_meta or {}).get("sent_time") or (self.old_meta or {}).get("time") or when)
        self._db.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)",
                             [("time", when), ("full_time", full_time), ("files", self.files), ("bytes", self.bytes),
                              ("count", count), ("sent_time", sent_at)])
        self._db.commit()
        self._close()
        os.replace(self._scratch, self._ledger)

    def discard(self) -> None:
        if self._closed:
            return
        self._close()
        self._scratch.unlink(missing_ok=True)

    def _close(self) -> None:
        self._closed = True
        try:
            self._db.close()
        except sqlite3.Error:
            pass

    @property
    def since(self) -> str:
        """The time of the last good backup, as shown in captions."""
        return time.strftime("%d/%m %H:%M", time.localtime(float(self.old_meta["time"]))) if self.old_meta else ""


def scan_sources(ledger_dir: Path, sources: list, skip_junk: bool, tag: str = "scan") -> Scan:
    """Walk the sources once. `tag` makes the scratch file unique (the task id)."""
    ledger_dir.mkdir(parents=True, exist_ok=True)
    key = source_key(sources)
    ledger = ledger_dir / f"{key}.db"
    _import_legacy(ledger_dir, key, ledger)
    scratch = ledger_dir / f"{key}.{tag}.db"
    db = _create(scratch)
    try:
        digest = hashlib.sha256()
        single = len(sources) == 1
        files = total = 0
        batch: list = []
        tops: set = set()
        for index, item in enumerate(sources):
            item = Path(item)
            is_file = item.is_file()
            prefix = f"{index}:" if item.name in tops else ""  # two sources with the same name must not overwrite each other
            tops.add(item.name)
            entries = [(item, item.name)] if is_file else packer.walk_files(item, skip_junk)
            for full, arc in entries:
                try:
                    st = full.stat()
                except OSError:
                    continue
                if single:  # the exact text older versions hashed, so a stored fingerprint still matches
                    digest.update((f"{arc}|{st.st_size}|{st.st_mtime_ns}" + ("" if is_file else "\n")).encode())
                batch.append((prefix + arc, st.st_size, st.st_mtime_ns))
                files += 1
                total += st.st_size
                if len(batch) >= BATCH:
                    db.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?)", batch)
                    batch.clear()
        db.executemany("INSERT OR REPLACE INTO files VALUES (?,?,?)", batch)
        db.commit()
        has_old, old_meta = _attach_old(db, ledger)
    except BaseException:
        db.close()
        scratch.unlink(missing_ok=True)
        raise
    return Scan(db, scratch, ledger, has_old, old_meta, digest.hexdigest(), files, total)


def _attach_old(db: sqlite3.Connection, ledger: Path) -> tuple:
    """Attach the last good ledger. A damaged one is dropped (the next backup is then a first backup)."""
    if not ledger.exists():
        db.execute("ATTACH DATABASE ':memory:' AS old")  # keeps the SQL valid; counts() is never used without an old ledger
        return False, None
    try:
        db.execute("ATTACH DATABASE ? AS old", (str(ledger),))
        meta = dict(db.execute("SELECT k, v FROM old.meta").fetchall())
        db.execute("SELECT 1 FROM old.files LIMIT 1").fetchall()
        if "time" not in meta:
            raise sqlite3.DatabaseError("no time in meta")
        return True, meta
    except sqlite3.Error:
        log.exception("the ledger %s is damaged: starting it again", ledger.name)
        try:
            db.execute("DETACH DATABASE old")
        except sqlite3.Error:
            pass
        ledger.unlink(missing_ok=True)
        db.execute("ATTACH DATABASE ':memory:' AS old")
        return False, None
