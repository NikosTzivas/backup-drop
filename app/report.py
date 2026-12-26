"""What the Telegram chat shows. One «card» per backup, readable without opening anything:

  who (name, Νο) · what kind (first / full / only changes) · when, how big, when the previous one was
  what changed, by folder, with technical files (.git, node_modules…) counted apart
  state: uploading -> done (or failed). The parts under it are silent and carry only «tag · 3/47».

Pure text building: nothing here talks to Telegram.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Optional

import packer

CAPTION_LIMIT = 1000  # Telegram allows 1024 characters under a file
NOISE_DIRS = frozenset((".git", "node_modules", "__pycache__", ".venv", "venv"))
NAMES_UP_TO = 12      # this few changed files are listed by name, more are summed up per folder
FOLDERS_UP_TO = 8
SIGNS = {"added": "➕", "modified": "✏️", "removed": "🗑"}
WORDS = {"added": "νέα", "modified": "αλλαγμένα", "removed": "διαγραμμένα"}


def number(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def ago(seconds: float) -> str:
    minutes = int(max(seconds, 0) // 60)
    if minutes < 1:
        return "μόλις τώρα"
    if minutes < 60:
        return f"{minutes} λεπτά πριν"
    hours = minutes // 60
    if hours < 48:
        return "1 ώρα πριν" if hours == 1 else f"{hours} ώρες πριν"
    return f"{hours // 24} μέρες πριν"


def took(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    if seconds < 60:
        return f"{seconds} δευτ."
    if seconds < 3600:
        return f"{seconds // 60} λεπτά"
    return f"{seconds // 3600} ώρ. {seconds % 3600 // 60} λεπτά"


def tag(name: str, when: float) -> str:
    """Tapping it in Telegram shows every message of this one backup."""
    slug = re.sub(r"\W+", "_", name).strip("_")[:30] or "backup"
    return f"#{slug}_{time.strftime('%d%m_%H%M', time.localtime(when))}"


def _is_noise(path: str) -> bool:
    return any(piece in NOISE_DIRS for piece in path.split("/")[:-1])


def _relative(path: str, strip_root: bool) -> str:
    return path.split("/", 1)[1] if strip_root and "/" in path else path


def summarize(changes, strip_root: bool) -> dict:
    """One pass over (kind, path) pairs; only counters and the first few names are kept, however long the list is."""
    real = {"added": 0, "modified": 0, "removed": 0}
    noise = 0
    folders: dict = {}
    names: list = []
    for kind, path in changes:
        if _is_noise(path):
            noise += 1
            continue
        real[kind] += 1
        rel = _relative(path, strip_root)
        if len(names) <= NAMES_UP_TO:
            names.append((kind, rel))
        folder = rel.split("/", 1)[0] if "/" in rel else ""
        folders.setdefault(folder, {"added": 0, "modified": 0, "removed": 0})[kind] += 1
    return {"real": real, "noise": noise, "folders": folders, "names": names, "total": sum(real.values()) + noise}


def _counts_line(counts: dict, words: bool = False) -> str:
    return " · ".join(f"{SIGNS[k]}{number(v)}" + (f" {WORDS[k]}" if words else "") for k, v in counts.items() if v)


def change_block(summary: Optional[dict], files: int, budget: int) -> tuple:
    """(text, complete). `complete` is False when some changed files are not named, so the full list goes as a file."""
    if summary is None:
        return f"🆕 ΠΡΩΤΟ backup αυτής της πηγής · {number(files)} αρχεία", True
    if not summary["total"]:
        return "🟰 Ίδιο με το προηγούμενο: δεν άλλαξε κανένα αρχείο", True
    real_total = sum(summary["real"].values())
    lines = ["Τι άλλαξε:", _counts_line(summary["real"], words=True) if real_total else "Μόνο τεχνικά αρχεία"]
    tail = f"⚙️ {number(summary['noise'])} τεχνικά αρχεία (.git, node_modules κ.λπ.)" if summary["noise"] else ""
    complete = summary["noise"] == 0
    if real_total <= NAMES_UP_TO:
        rows = [f"{SIGNS[kind]} {name if len(name) <= 70 else '…' + name[-69:]}" for kind, name in summary["names"]]
    else:
        complete = False
        ordered = sorted(summary["folders"].items(), key=lambda item: (-sum(item[1].values()), item[0]))
        rows = [f"📁 {folder or '(αρχεία στον κεντρικό φάκελο)'}  {_counts_line(c)}" for folder, c in ordered]
    limit = NAMES_UP_TO if real_total <= NAMES_UP_TO else FOLDERS_UP_TO
    used = len("\n".join(lines + [tail])) + 40  # room for the «… και N ακόμα» line
    shown = 0
    for row in rows[:limit]:
        if used + len(row) + 1 > budget:
            break
        lines.append(row)
        used += len(row) + 1
        shown += 1
    if shown < len(rows):
        complete = False
        lines.append(f"… και {number(len(rows) - shown)} ακόμα")
    if tail:
        lines.append(tail)
    return "\n".join(lines), complete


class Card:
    """Everything known about one backup of one source. `text()` renders it for any moment of its life."""

    def __init__(self, *, name: str, nth: int, when: float, size: int, parts: int, source: str, kind: str, files: int,
                 summary: Optional[dict], previous: Optional[float] = None, base: Optional[float] = None,
                 digest: str = "", file_name: str = ""):
        self.name, self.nth, self.when, self.size, self.parts, self.source = name, nth, when, size, parts, source
        self.kind, self.files, self.summary, self.previous, self.base = kind, files, summary, previous, base
        self.digest, self.file_name = digest, file_name
        self.tag = tag(name, when)

    def _kind_line(self) -> str:
        if self.kind == "changes":
            return f"🧩 Μόνο τα αρχεία που άλλαξαν · {self.source}"
        return f"📦 Πλήρες backup · {self.source}"

    def _restore(self) -> str:
        if self.kind == "changes":
            day = time.strftime("%d/%m", time.localtime(self.base or self.when))
            return f"♻️ Επαναφορά: πρώτα το πλήρες backup ({day}), μετά τα «changes» με τη σειρά"
        if self.parts > 1:
            return (f"♻️ Επαναφορά: κατέβασε και τα {self.parts} κομμάτια → καρτέλα «Ένωση»\n"
                    f"(ή: cat {self.file_name}.0* > {self.file_name})")
        return ""

    def text(self, state: str, *, done: int = 0, elapsed: float = 0.0, error: str = "", limit: int = 3800,
             eta: Optional[float] = None, speed: Optional[float] = None) -> tuple:
        """state: "upload" | "done" | "failed". Returns (text, change list complete)."""
        icon = {"upload": "⏳", "done": "✅", "failed": "❌"}[state]
        status = {"upload": f"ανεβαίνει {done}/{self.parts}", "done": "ολοκληρώθηκε", "failed": "ΑΠΕΤΥΧΕ"}[state]
        head = [f"{icon} {self.name} · Backup #{self.nth}", status, "",
                self._kind_line(),
                f"🕘 {time.strftime('%d/%m/%Y %H:%M', time.localtime(self.when))}",
                f"💾 {packer.human(self.size)}" + (f" σε {self.parts} κομμάτια" if self.parts > 1 else "")]
        if self.previous:
            head.append(f"⏮ Προηγούμενο: {time.strftime('%d/%m %H:%M', time.localtime(self.previous))} ({ago(self.when - self.previous)})")
        if state == "done" and self.parts > 1:
            head.append(f"⏱ Διάρκεια: {took(elapsed)}")
        if state == "upload":
            head.append(f"⏱ Απομένουν περίπου {took(eta)} · {packer.human(speed)}/s" if eta is not None and speed
                        else "⏱ Υπολογίζω τον χρόνο…")
        tail = [""]
        if state == "upload":
            tail.append("Αν δεν γράψει ✅, το backup δεν είναι πλήρες.")
        elif state == "failed":
            tail.append(f"Στάλθηκαν {done}/{self.parts} κομμάτια: ΔΕΝ είναι πλήρες backup. Θα ξαναγίνει από την αρχή.")
            tail.append(f"Αιτία: {error[:200]}")
        else:
            restore = self._restore()
            if restore:
                tail.append(restore)
            if self.digest:
                tail.append(f"sha256: {self.digest}")
        tail.append(self.tag)
        budget = limit - len("\n".join(head + tail)) - 4
        block, complete = change_block(self.summary, self.files, budget)
        return "\n".join(head + [""] + [block] + tail), complete

    def part_caption(self, index: int) -> str:
        text = f"{self.tag} · κομμάτι {index}/{self.parts}"
        if index == self.parts and self.digest:
            text += f"\nsha256: {self.digest}"
        return text


def write_full_list(path: Path, title: str, changes, strip_root: bool) -> Path:
    """Every changed file, one per line, technical files at the end. `changes()` is called twice and streamed."""
    with open(path, "w", encoding="utf-8", errors="replace") as out:
        out.write(title + "\n\n")
        for noisy in (False, True):
            if noisy:
                out.write("\n--- τεχνικά αρχεία (.git, node_modules κ.λπ.) ---\n")
            for kind, name in changes():
                if _is_noise(name) == noisy:
                    out.write(f"{SIGNS[kind]} {_relative(name, strip_root)}\n")
    return path
