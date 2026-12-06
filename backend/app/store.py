"""Projects live on disk: data/projects/<id>/{project.json, pages/, clean/}.

Concurrency rules:
- one shared Project object per id, guarded by a per-project threading lock;
- every write goes through a unique temp file and os.replace, so a crash or a
  concurrent writer can never leave a half-written project.json;
- SSE events are published from worker threads through the event loop.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np

from .config import settings
from .models import Project

ROOT = settings.data_dir / "projects"
_CACHE_MAX = 32

_cache: OrderedDict[str, Project] = OrderedDict()
_save_locks: dict[str, threading.RLock] = {}
_save_locks_guard = threading.Lock()


def _root() -> Path:
    ROOT.mkdir(parents=True, exist_ok=True)
    return ROOT


def project_lock(pid: str) -> threading.RLock:
    """Serializes mutations and saves of one project across threads."""
    with _save_locks_guard:
        return _save_locks.setdefault(pid, threading.RLock())


def project_dir(pid: str) -> Path:
    d = (_root() / pid).resolve()
    if d.parent != ROOT.resolve():
        raise ValueError("bad project id")
    return d


def page_path(pid: str, file: str) -> Path:
    return project_dir(pid) / "pages" / file


def clean_path(pid: str, index: int) -> Path:
    return project_dir(pid) / "clean" / f"{index:04d}.png"


def final_path(pid: str, index: int) -> Path:
    return project_dir(pid) / "final" / f"{index:04d}.png"


def load(pid: str) -> Project:
    """One shared object per project, so the pipeline and user edits never overwrite each other."""
    if pid in _cache:
        _cache.move_to_end(pid)
        return _cache[pid]
    path = project_dir(pid) / "project.json"
    project = Project.model_validate_json(path.read_text("utf-8"))
    _cache[pid] = project
    _cache.move_to_end(pid)
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return project


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _meta(project: Project) -> dict:
    return {
        "id": project.id,
        "title": project.title,
        "created_at": project.created_at,
        "pages": len(project.pages),
        "translated": sum(p.status == "translated" for p in project.pages),
        "running": project.running,
    }


def save(project: Project, changed_page_index: int | None = None) -> None:
    with project_lock(project.id):
        _cache[project.id] = project
        _cache.move_to_end(project.id)
        d = project_dir(project.id)
        payload = project.model_dump_json(indent=1)
        _atomic_write(d / "project.json", payload)
        _atomic_write(d / "meta.json", json.dumps(_meta(project), ensure_ascii=False))

    # A page update is enough for the UI; the full project is sent on structural
    # changes and on connect, not on every single stage of every page.
    if changed_page_index is not None and 0 <= changed_page_index < len(project.pages):
        bus.publish(
            project.id,
            {"type": "page", "page": json.loads(project.pages[changed_page_index].model_dump_json())},
        )
    else:
        bus.publish(project.id, {"type": "project", "project": json.loads(payload)})


def list_meta() -> list[dict]:
    """Cheap project listing: reads the small meta.json, not the whole chapter."""
    out: list[dict] = []
    for d in _root().iterdir():
        if not d.is_dir():
            continue
        meta = d / "meta.json"
        if meta.exists():
            try:
                out.append(json.loads(meta.read_text("utf-8")))
                continue
            except (OSError, json.JSONDecodeError):
                pass
        if (d / "project.json").exists():
            try:
                m = _meta(load(d.name))
            except Exception:
                continue
            # Backfill the sidecar so the next listing stays cheap.
            try:
                _atomic_write(meta, json.dumps(m, ensure_ascii=False))
            except OSError:
                pass
            out.append(m)
    return sorted(out, key=lambda m: m.get("created_at", 0), reverse=True)


def list_all() -> list[Project]:
    out = []
    for d in _root().iterdir():
        if (d / "project.json").exists():
            try:
                out.append(load(d.name))
            except Exception:
                continue
    return sorted(out, key=lambda p: p.created_at, reverse=True)


def delete(pid: str) -> None:
    with project_lock(pid):
        _cache.pop(pid, None)
        shutil.rmtree(project_dir(pid), ignore_errors=True)
    with _save_locks_guard:
        _save_locks.pop(pid, None)


def read_image(path: Path) -> np.ndarray:
    data = np.frombuffer(path.read_bytes(), np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"cannot read image {path.name}")
    return img


def write_png(path: Path, img: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise ValueError("cannot encode png")
    path.write_bytes(buf.tobytes())


class Bus:
    """In-memory pub/sub for server-sent events, safe to call from any thread."""

    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, pid: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subs.setdefault(pid, set()).add(q)
        return q

    def unsubscribe(self, pid: str, q: asyncio.Queue) -> None:
        subs = self._subs.get(pid)
        if subs is not None:
            subs.discard(q)
            if not subs:
                self._subs.pop(pid, None)

    def publish(self, pid: str, event: dict) -> None:
        loop = self._loop
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if loop is not None and current is not loop:
            try:
                loop.call_soon_threadsafe(self._deliver, pid, event)
            except RuntimeError:  # loop already closed
                pass
            return
        self._deliver(pid, event)

    def _deliver(self, pid: str, event: dict) -> None:
        for q in list(self._subs.get(pid, ())):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(event)


bus = Bus()
