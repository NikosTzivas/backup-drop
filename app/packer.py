"""Turn what you dropped into something Telegram accepts: zip a folder, split a big file into parts.

Telegram bots can upload at most 50 MB per file, so anything bigger is cut into 49 MiB parts
(file.zip.001, file.zip.002, ...). Joining them back is one command:  cat file.zip.0* > file.zip
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Callable, Iterable, Optional

MAX_PART = 49 * 1024 * 1024
JUNK_NAMES = {".DS_Store", ".Spotlight-V100", ".Trashes", ".fseventsd", ".TemporaryItems", ".localized", "Thumbs.db", "desktop.ini"}

Progress = Optional[Callable[[str], None]]


class PackError(Exception):
    """Something we can explain to the user (Greek message)."""


def human(size: float) -> str:
    size = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def stamp(now: Optional[float] = None) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(now if now is not None else time.time()))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _walk_files(root: Path, skip_junk: bool) -> Iterable[tuple[Path, str]]:
    """Yield (file, name inside the zip). Symlinked folders are not followed (no endless loops)."""
    for current, dirs, files in os.walk(root, followlinks=False):
        if skip_junk:
            dirs[:] = [d for d in dirs if d not in JUNK_NAMES]
        dirs.sort()
        for name in sorted(files):
            if skip_junk and name in JUNK_NAMES:
                continue
            full = Path(current) / name
            yield full, (Path(root.name) / full.relative_to(root)).as_posix()


def folder_stats(path: Path, time_limit: float = 2.0, skip_junk: bool = True) -> dict:
    """Count files and bytes, but give up after `time_limit` seconds so a huge folder never freezes the window."""
    started = time.monotonic()
    files = total = 0
    for full, _ in _walk_files(path, skip_junk):
        try:
            total += full.stat().st_size
            files += 1
        except OSError:
            pass
        if time.monotonic() - started > time_limit:
            return {"files": files, "bytes": total, "truncated": True}
    return {"files": files, "bytes": total, "truncated": False}


def fingerprint(path: Path, skip_junk: bool = True) -> str:
    """A short hash of (name, size, modified time) of everything inside. Same hash = nothing changed."""
    digest = hashlib.sha256()
    path = Path(path)
    if path.is_file():
        st = path.stat()
        digest.update(f"{path.name}|{st.st_size}|{st.st_mtime_ns}".encode())
        return digest.hexdigest()
    for full, arc in _walk_files(path, skip_junk):
        try:
            st = full.stat()
        except OSError:
            continue
        digest.update(f"{arc}|{st.st_size}|{st.st_mtime_ns}\n".encode())
    return digest.hexdigest()


MANIFEST_LIMIT = 200_000  # more files than this: no per-file change list (counts would cost too much memory and time)


def manifest(paths: Iterable[Path], skip_junk: bool = True, limit: int = MANIFEST_LIMIT) -> Optional[dict]:
    """{name inside the zip: [size, mtime_ns]} for everything that would be backed up, or None if there are too many files."""
    out: dict = {}
    for index, item in enumerate(paths):
        item = Path(item)
        entries = [(item, item.name)] if item.is_file() else _walk_files(item, skip_junk)
        for full, arc in entries:
            try:
                st = full.stat()
            except OSError:
                continue
            key = arc if arc not in out else f"{index}:{arc}"
            out[key] = [st.st_size, st.st_mtime_ns]
            if len(out) > limit:
                return None
    return out


def diff(old: dict, new: dict) -> dict:
    """What changed between two manifests. 'Modified' = size or modified-time differs (content is not read)."""
    return {
        "added": sorted(k for k in new if k not in old),
        "modified": sorted(k for k in new if k in old and list(old[k]) != list(new[k])),
        "removed": sorted(k for k in old if k not in new),
    }


def change_lines(d: dict) -> list:
    return [f"➕ {k}" for k in d["added"]] + [f"✏️ {k}" for k in d["modified"]] + [f"🗑 {k}" for k in d["removed"]]


def change_header(d: Optional[dict], since: str, files: int) -> str:
    """One line: first backup / nothing changed / counts."""
    if d is None:
        return f"🆕 Πρώτο backup αυτής της πηγής · {files} αρχεία"
    if not (d["added"] or d["modified"] or d["removed"]):
        return f"✅ Καμία αλλαγή από το προηγούμενο backup ({since})"
    return f"🔄 Από το προηγούμενο backup ({since}): ➕{len(d['added'])} ✏️{len(d['modified'])} 🗑{len(d['removed'])}"


def fit_changes(header: str, d: Optional[dict], budget: int) -> tuple:
    """The header plus as many change lines as fit in `budget` characters. Returns (text, complete)."""
    lines = change_lines(d) if d else []
    reserve = 70  # room for the closing "… και N ακόμα" line
    text = header
    for index, line in enumerate(lines):
        remaining = len(lines) - index
        if len(text) + 1 + len(line) + (0 if remaining == 1 else reserve) > budget:
            return text + f"\n… και {remaining} ακόμα (όλη η λίστα στο επόμενο μήνυμα)", False
        text += "\n" + line
    return text, True


def check_free_space(dest_dir: Path, needed: int, margin: int = 1024 ** 3) -> None:
    """The temporary zip lives on this Mac's disk until it is sent. Refuse early instead of filling the disk."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(dest_dir).free
    if needed + margin > free:
        raise PackError(
            f"Δεν χωράει το προσωρινό zip: χρειάζονται έως {human(needed)} και ο δίσκος έχει ελεύθερα {human(free)} "
            f"(κρατάω και 1 GB περιθώριο)."
        )


def zip_paths(paths: list[Path], dest_dir: Path, zip_name: str, skip_junk: bool = True, progress: Progress = None) -> tuple[Path, dict]:
    """Zip one or many files/folders into dest_dir/zip_name. Each item keeps its own top-level name, like Finder's Compress."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / zip_name
    used: set[str] = set()
    count = skipped = 0
    skipped_names: list[str] = []
    total_bytes = 0

    def unique(top: str) -> str:
        """Same name twice (two different folders both called "photos"): the second becomes photos-2, keeping the extension."""
        stem, dot, ext = top.rpartition(".")
        if not dot or not stem:  # no extension, or a hidden name like ".env"
            stem, ext = top, ""
        else:
            ext = "." + ext
        candidate, n = top, 2
        while candidate in used:
            candidate = f"{stem}-{n}{ext}"
            n += 1
        used.add(candidate)
        return candidate

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True, strict_timestamps=False) as archive:
        for item in paths:
            item = Path(item)
            top = unique(item.name or "item")
            if item.is_dir():
                for full, arc in _walk_files(item, skip_junk):
                    inner = Path(arc).parts[1:]
                    arcname = Path(top, *inner).as_posix()
                    try:
                        archive.write(full, arcname)
                        count += 1
                        total_bytes += full.stat().st_size
                    except (OSError, ValueError):
                        skipped += 1
                        if len(skipped_names) < 5:
                            skipped_names.append(full.name)
                    if progress and count and count % 200 == 0:
                        progress(f"{count} αρχεία…")
                # keep empty folders too
                for current, dirs, files in os.walk(item):
                    if not dirs and not files:
                        rel = Path(current).relative_to(item)
                        archive.write(current, Path(top, rel).as_posix() + "/")
            else:
                try:
                    archive.write(item, top)
                    count += 1
                    total_bytes += item.stat().st_size
                except (OSError, ValueError):
                    skipped += 1
                    skipped_names.append(item.name)
    if count == 0:
        target.unlink(missing_ok=True)
        hint = " Αν είναι φάκελος όπως Documents ή Desktop, δώσε στο app άδεια στο System Settings → Privacy & Security → Files and Folders (ή Full Disk Access)." if skipped else " Ο φάκελος είναι άδειος."
        raise PackError("Δεν μπόρεσα να διαβάσω κανένα αρχείο." + hint)
    return target, {"files": count, "skipped": skipped, "skipped_names": skipped_names, "source_bytes": total_bytes}


def split_file(path: Path, dest_dir: Path, part_size: int = MAX_PART) -> list[Path]:
    """Cut a big file into parts of at most `part_size` bytes. A file that already fits is returned as is."""
    path = Path(path)
    size = path.stat().st_size
    if size <= part_size:
        return [path]
    dest_dir.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    with open(path, "rb") as source:
        index = 1
        while True:
            part = dest_dir / f"{path.name}.{index:03d}"
            written = 0
            with open(part, "wb") as out:
                while written < part_size:
                    block = source.read(min(1024 * 1024, part_size - written))
                    if not block:
                        break
                    out.write(block)
                    written += len(block)
            if written == 0:
                part.unlink(missing_ok=True)
                break
            parts.append(part)
            index += 1
    return parts


# ---------- joining the parts back together ----------
PART_RE = re.compile(r"^(?P<base>.+)\.(?P<num>\d{3,})$")
SHA_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")


def group_parts(paths) -> list[dict]:
    """Looks at files (and the files inside folders) named `<name>.001`, `<name>.002`… and groups them by `<name>`.
    Each group says whether it is complete: starts at 001, no gaps, no number twice."""
    found: dict[str, dict[int, list[Path]]] = {}
    files: list[Path] = []
    for raw in paths or []:
        path = Path(raw)
        try:
            if path.is_dir():
                files.extend(sorted(child for child in path.iterdir() if child.is_file()))
            elif path.is_file():
                files.append(path)
        except OSError:
            continue
    for file in files:
        match = PART_RE.match(file.name)
        if match:
            found.setdefault(match["base"], {}).setdefault(int(match["num"]), []).append(file)
    groups = []
    for base in sorted(found):
        numbers = sorted(found[base])
        problems, warnings = [], []
        duplicates = [n for n in numbers if len(found[base][n]) > 1]
        missing = [n for n in range(1, numbers[-1] + 1) if n not in found[base]]
        if duplicates:
            problems.append("Το ίδιο κομμάτι υπάρχει δύο φορές: " + ", ".join(f"{n:03d}" for n in duplicates))
        if missing:
            problems.append("Λείπουν: " + ", ".join(f"{n:03d}" for n in missing[:8]) + (" …" if len(missing) > 8 else ""))
        chosen = [found[base][n][0] for n in numbers]
        sizes = [f.stat().st_size for f in chosen]
        if len(sizes) > 1 and any(size != sizes[0] for size in sizes[:-1]):
            odd = next(n for n, size in zip(numbers, sizes[:-1]) if size != sizes[0])
            warnings.append(f"Το κομμάτι {odd:03d} έχει διαφορετικό μέγεθος από το πρώτο: ίσως δεν κατέβηκε ολόκληρο.")
        groups.append({
            "base": base, "paths": [str(f) for f in chosen], "count": len(chosen), "bytes": sum(sizes),
            "ok": not problems, "problems": problems, "warnings": warnings,
        })
    return groups


def join_parts(parts, dest, progress=None) -> dict:
    """Writes the parts one after another into `dest` (through a temporary file, so a failure never leaves half a file there).
    Returns {"bytes", "sha256"} — the hash of the joined file, the same one the last part's caption carries."""
    dest = Path(dest)
    sources = [Path(p) for p in parts]
    total = sum(p.stat().st_size for p in sources)
    free = shutil.disk_usage(dest.parent).free
    if total + 64 * 1024 * 1024 > free:
        raise PackError(f"Δεν χωράει στον δίσκο: χρειάζονται {human(total)} και υπάρχουν ελεύθερα {human(free)}.")
    tmp = dest.with_name(dest.name + ".joining")
    digest = hashlib.sha256()
    done = 0
    try:
        with open(tmp, "wb") as out:
            for source in sources:
                with open(source, "rb") as handle:
                    while True:
                        block = handle.read(1024 * 1024)
                        if not block:
                            break
                        out.write(block)
                        digest.update(block)
                        done += len(block)
                        if progress:
                            progress(done, total)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return {"bytes": done, "sha256": digest.hexdigest()}
