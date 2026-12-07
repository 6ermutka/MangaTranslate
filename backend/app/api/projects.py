"""Lab projects: upload pages, run the staged pipeline, edit regions, SSE."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

import cv2
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

from .. import pipeline, prefs, store, typesetter, usage
from ..models import Character, Gender, Kind, Page, Project
from ..translator import annotate
from .deps import IMAGE_EXT, get_page, get_project, natural_key

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("")
def list_projects():
    return [
        {
            "id": m["id"], "title": m.get("title", ""), "created_at": m.get("created_at", 0),
            "pages": m.get("pages", 0), "translated": m.get("translated", 0),
            "running": m.get("running", False),
            "cover": f"/api/projects/{m['id']}/pages/0/original" if m.get("pages") else None,
        }
        for m in store.list_meta()
    ]


@router.post("")
async def create_project(
    files: list[UploadFile] = File(...),
    title: str = Form(""),
    source_lang: str = Form("en"),
    target_lang: str = Form(""),  # empty: the language from the settings
):
    images = [f for f in files if Path(f.filename or "").suffix.lower() in IMAGE_EXT]
    if not images:
        raise HTTPException(400, "Нужны изображения: PNG, JPG или WEBP")
    images.sort(key=lambda f: natural_key(f.filename or ""))

    pid = uuid.uuid4().hex[:12]
    project = Project(
        id=pid, title=title.strip() or Path(images[0].filename or "Глава").stem,
        source_lang=source_lang, target_lang=target_lang or prefs.target_lang(), created_at=time.time(),
    )
    try:
        for i, f in enumerate(images):
            name = f"{i:04d}{Path(f.filename or '').suffix.lower()}"
            path = store.page_path(pid, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(await f.read())
            try:
                img = await asyncio.to_thread(store.read_image, path)
            except ValueError:
                path.unlink(missing_ok=True)
                continue
            h, w = img.shape[:2]
            project.pages.append(Page(index=len(project.pages), file=name, width=w, height=h))
        if not project.pages:
            raise HTTPException(400, "Не удалось прочитать ни одного изображения")
        store.save(project)
    except BaseException:
        store.delete(pid)  # never leave half-written uploads behind
        raise
    return project


@router.get("/{pid}")
def read_project(pid: str):
    return get_project(pid)


class ProjectPatch(BaseModel):
    title: str | None = None
    characters: list[Character] | None = None
    glossary: dict[str, str] | None = None


@router.patch("/{pid}")
def patch_project(pid: str, patch: ProjectPatch):
    p = get_project(pid)
    with store.project_lock(pid):
        for k in patch.model_dump(exclude_none=True):
            setattr(p, k, getattr(patch, k))
        store.save(p)
    return p


@router.delete("/{pid}")
async def delete_project(pid: str):
    await pipeline.stop(pid)  # let the run unwind before the files disappear
    store.delete(pid)
    _previews.drop_project(pid)
    return {"ok": True}


# ── Pipeline ─────────────────────────────────────────────────────────────


class RunRequest(BaseModel):
    pages: list[int] | None = None
    force: bool = False


@router.post("/{pid}/run")
async def run(pid: str, req: RunRequest):
    get_project(pid)
    if not await pipeline.start(pid, req.pages, req.force):
        raise HTTPException(409, "Перевод уже идёт")
    return {"ok": True}


@router.post("/{pid}/stop")
async def stop(pid: str):
    await pipeline.stop(pid)
    return {"ok": True}


@router.get("/{pid}/events")
async def events(pid: str, request: Request):
    project = get_project(pid)
    q = store.bus.subscribe(pid)

    async def stream():
        try:
            yield f"data: {json.dumps({'type': 'project', 'project': project.model_dump()}, ensure_ascii=False)}\n\n"
            while not await request.is_disconnected():
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except TimeoutError:
                    yield ": ping\n\n"
        finally:
            store.bus.unsubscribe(pid, q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ── Pages and regions ────────────────────────────────────────────────────


class PreviewCache:
    """Encoded detected/annotated previews.

    The key includes the page's regions, so any edit or new pipeline result
    produces a new key and a stale preview is never served. Least recently
    used entries are dropped past `max_items`.
    """

    def __init__(self, max_items: int = 64) -> None:
        self.max_items = max_items
        self._items: OrderedDict[tuple[str, int, str, str], bytes] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(pid: str, page: Page, variant: str) -> tuple[str, int, str, str]:
        return pid, page.index, variant, page.model_dump_json()

    def get(self, key: tuple[str, int, str, str]) -> bytes | None:
        with self._lock:
            data = self._items.get(key)
            if data is not None:
                self._items.move_to_end(key)
            return data

    def put(self, key: tuple[str, int, str, str], data: bytes) -> None:
        with self._lock:
            self._items[key] = data
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)

    def drop_project(self, pid: str) -> None:
        with self._lock:
            for key in [k for k in self._items if k[0] == pid]:
                del self._items[key]


_previews = PreviewCache()


def _render_preview(pid: str, page: Page, variant: str) -> bytes:
    key = _previews.key(pid, page, variant)
    cached = _previews.get(key)
    if cached is not None:
        return cached
    img = store.read_image(store.page_path(pid, page.file))
    img = annotate(img, page, show_text=variant == "annotated")
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise HTTPException(500, "cannot encode preview")
    data = buf.tobytes()
    _previews.put(key, data)
    return data


# Declared before the {variant} route, which would otherwise take "regions".
@router.get("/{pid}/pages/{index}/regions")
def page_regions(pid: str, index: int):
    page = get_page(get_project(pid), index)
    return {"width": page.width, "height": page.height, "status": page.status, "regions": page.regions}


@router.get("/{pid}/pages/{index}/{variant}")
def page_image(pid: str, index: int, variant: str):
    p = get_project(pid)
    page = get_page(p, index)

    if variant in ("detected", "annotated"):
        return Response(
            content=_render_preview(pid, page, variant), media_type="image/jpeg",
            headers={"Cache-Control": "no-cache"},
        )

    original = store.page_path(pid, page.file)
    clean = store.clean_path(pid, index)
    candidates = {
        "original": [original],
        "clean": [clean, original],
        "translated": [store.final_path(pid, index), clean, original],
    }.get(variant)
    if candidates is None:
        raise HTTPException(404)
    path = next((c for c in candidates if c.exists()), original)
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


class RegionPatch(BaseModel):
    translation: str | None = None
    source: str | None = None
    speaker: str | None = None
    gender: Gender | None = None
    addressee_gender: Gender | None = None
    kind: Kind | None = None


@router.patch("/{pid}/pages/{index}/regions/{rid}")
def patch_region(pid: str, index: int, rid: int, patch: RegionPatch):
    p = get_project(pid)
    page = get_page(p, index)
    region = next((r for r in page.regions if r.id == rid), None)
    if not region:
        raise HTTPException(404, "region not found")
    with store.project_lock(pid):
        for k in patch.model_dump(exclude_none=True):
            setattr(region, k, getattr(patch, k))
        store.save(p, changed_page_index=index)
    _rerender(p, page)
    return region


def _rerender(p: Project, page: Page) -> None:
    """Redraw the finished page so an edited translation shows up at once."""
    final = store.final_path(p.id, page.index)
    if not final.exists():
        return  # not typeset yet: the pipeline will draw the edited text
    clean = store.clean_path(p.id, page.index)
    img = store.read_image(clean if clean.exists() else store.page_path(p.id, page.file))
    store.write_png(final, typesetter.render_page(img, page.regions, p.target_lang))


@router.get("/{pid}/usage")
def project_usage(pid: str):
    get_project(pid)
    return usage.by_scope(f"project:{pid}").get(f"project:{pid}") or usage._empty()
