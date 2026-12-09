"""Titles and chapters: data/titles/<id>/{title.json, cover.*}.

A title is a manual catalogue entry (name, author, description, cover) with an
ordered list of chapters. A chapter may point at a processed project, so the
library links a title straight to the translated pages.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path

from .config import settings
from .models import Chapter, Character, Title

ROOT = settings.data_dir / "titles"
_lock = threading.RLock()


class LibraryError(RuntimeError):
    pass


def _root() -> Path:
    ROOT.mkdir(parents=True, exist_ok=True)
    return ROOT


def title_dir(tid: str) -> Path:
    d = (_root() / tid).resolve()
    if d.parent != ROOT.resolve():
        raise ValueError("bad title id")
    return d


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load(tid: str) -> Title:
    path = title_dir(tid) / "title.json"
    if not path.exists():
        raise FileNotFoundError(tid)
    return Title.model_validate_json(path.read_text("utf-8"))


def save(title: Title) -> Title:
    with _lock:
        d = title_dir(title.id)
        d.mkdir(parents=True, exist_ok=True)
        _atomic_write(d / "title.json", title.model_dump_json(indent=1))
    return title


def save_chapter(tid: str, chapter: Chapter) -> bool:
    """Write one chapter into the title as it is on disk right now.

    Chapter jobs run in parallel and each holds an old copy of the title;
    saving that whole copy would wipe chapters another job just added (and
    roll their pages back). Only this chapter's fields are replaced, and a
    chapter deleted meanwhile is not resurrected.
    """
    with _lock:
        try:
            title = load(tid)
        except (FileNotFoundError, ValueError):
            return False
        found = False
        chapters = []
        for existing in title.chapters:
            if existing.id == chapter.id:
                chapters.append(chapter)
                found = True
            else:
                chapters.append(existing)
        if not found:
            return False
        title.chapters = chapters
        save(title)
    return True


def list_titles() -> list[Title]:
    out: list[Title] = []
    for d in _root().iterdir():
        if not d.is_dir() or not (d / "title.json").exists():
            continue
        try:
            out.append(load(d.name))
        except Exception:
            continue
    return sorted(out, key=lambda t: t.name.casefold())


def create(
    name: str,
    author: str = "",
    description: str = "",
    cover_bytes: bytes | None = None,
    cover_ext: str = "",
) -> Title:
    name = name.strip()
    if not name:
        raise LibraryError("У тайтла должно быть название")
    tid = uuid.uuid4().hex[:12]
    title = Title(
        id=tid,
        name=name[:200],
        author=author.strip()[:200],
        description=description.strip()[:2000],
        created_at=time.time(),
    )
    d = title_dir(tid)
    d.mkdir(parents=True, exist_ok=True)
    if cover_bytes and cover_ext:
        cover_name = f"cover{cover_ext}"
        (d / cover_name).write_bytes(cover_bytes)
        title.cover = cover_name
    save(title)
    return title


def update(tid: str, **fields) -> Title:
    with _lock:
        title = load(tid)
        for key in ("name", "author", "description", "source_lang", "font"):
            if key in fields and fields[key] is not None:
                setattr(title, key, str(fields[key]).strip())
        if fields.get("glossary") is not None:
            title.glossary = {
                str(k).strip(): str(v).strip()
                for k, v in fields["glossary"].items()
                if str(k).strip() and str(v).strip()
            }
        if not title.name:
            raise LibraryError("У тайтла должно быть название")
        return save(title)


def set_characters(tid: str, characters: list[Character]) -> Title:
    with _lock:
        title = load(tid)
        seen: set[str] = set()
        title.characters = []
        for ch in characters:
            name = ch.name.strip()
            if name and name.lower() not in seen:
                seen.add(name.lower())
                title.characters.append(ch.model_copy(update={"name": name, "notes": ch.notes.strip()}))
        return save(title)


def remember_characters(tid: str, characters: list[Character]) -> None:
    """Merge characters met in a chapter into the title's memory.

    Re-reads the title under the lock: a chapter job's snapshot is stale.
    A gender set before (by hand or by an earlier chapter) is kept.
    """
    with _lock:
        try:
            title = load(tid)
        except FileNotFoundError:
            return
        known = {c.name.lower(): c for c in title.characters}
        for ch in characters:
            existing = known.get(ch.name.lower())
            if existing is None:
                title.characters.append(ch.model_copy())
                known[ch.name.lower()] = title.characters[-1]
            else:
                if existing.gender == "unknown":
                    existing.gender = ch.gender
                if not existing.notes:
                    existing.notes = ch.notes
        save(title)


def delete(tid: str) -> None:
    with _lock:
        shutil.rmtree(title_dir(tid), ignore_errors=True)


def add_chapter(
    tid: str,
    name: str,
    project_id: str | None = None,
    mangadex_id: str | None = None,
    number: str = "",
    language: str = "",
) -> Chapter:
    with _lock:
        title = load(tid)
        name = name.strip() or f"Глава {len(title.chapters) + 1}"
        chapter = Chapter(
            id=uuid.uuid4().hex[:8],
            name=name[:200],
            project_id=(project_id or "").strip() or None,
            created_at=time.time(),
            mangadex_id=(mangadex_id or "").strip() or None,
            number=number.strip()[:32],
            language=language.strip()[:16],
        )
        title.chapters.append(chapter)
        save(title)
    return chapter


def remove_chapter(tid: str, cid: str) -> bool:
    with _lock:
        title = load(tid)
        before = len(title.chapters)
        title.chapters = [c for c in title.chapters if c.id != cid]
        if len(title.chapters) == before:
            return False
        save(title)
        shutil.rmtree(scans_path(tid, cid), ignore_errors=True)
    return True


# ── Scans of a chapter uploaded by hand ──────────────────────────────────
#
# Kept apart from title.json, which every request parses: a chapter of
# 1 000×1 500 scans is tens of megabytes of base64, and loading it to answer
# "what chapters does this title have" would make the library crawl. The
# scans still live as base64 inside a JSON file, one per chapter.

def scans_path(tid: str, cid: str) -> Path:
    d = _root() / tid / "scans"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{cid}.json"


def save_scans(tid: str, cid: str, pages: list[tuple[str, bytes]]) -> None:
    """Write one JSON file holding every page as base64, in order."""
    payload = {
        "pages": [
            {"mime": mime, "data": base64.b64encode(data).decode("ascii")}
            for mime, data in pages
        ]
    }
    path = scans_path(tid, cid)
    _atomic_write(path, json.dumps(payload, ensure_ascii=False))


def load_scans(tid: str, cid: str) -> list[tuple[str, bytes]]:
    path = scans_path(tid, cid)
    if not path.exists():
        return []
    raw = json.loads(path.read_text("utf-8"))
    return [
        (str(p.get("mime") or "image/png"), base64.b64decode(p.get("data") or ""))
        for p in raw.get("pages", [])
    ]


def has_scans(tid: str, cid: str) -> bool:
    return scans_path(tid, cid).exists()


def load_scan(tid: str, cid: str, index: int) -> tuple[str, bytes]:
    pages = load_scans(tid, cid)
    if not 0 <= index < len(pages):
        raise FileNotFoundError("страница не найдена")
    return pages[index]


def cover_path(title: Title) -> Path | None:
    if not title.cover:
        return None
    path = title_dir(title.id) / title.cover
    return path if path.exists() else None
