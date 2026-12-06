from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import cv2
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ValidationError

from . import chapters, detector, library, llm, mangadex, pipeline, store
from .config import settings
from .models import Character, Gender, Kind, Page, Project, Title
from .translator import annotate

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

# Our own loggers (chapters, pipeline, detector) must reach the console the
# server runs in: uvicorn only configures its own ones, the root stays silent.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logging.getLogger().setLevel(logging.INFO)
# Keep the console readable: one line per page beats a flood of HTTP traces.
for _noisy in ("httpx", "httpcore", "PIL", "huggingface_hub", "urllib3"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.ensure_dirs()
    store.bus.bind_loop(asyncio.get_running_loop())
    for p in store.list_all():  # nothing survives a restart
        if p.running:
            p.running = False
            store.save(p)
    await asyncio.to_thread(detector._session)  # warm up the model
    try:
        yield
    finally:
        for p in list(pipeline._tasks):
            await pipeline.stop(p)
        await llm.aclose()


app = FastAPI(title="MangaTranslate", lifespan=lifespan)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # For development. Restrict in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_project(pid: str) -> Project:
    try:
        return store.load(pid)
    except (FileNotFoundError, ValueError, OSError, ValidationError, json.JSONDecodeError):
        raise HTTPException(404, "project not found")


def get_title(tid: str) -> Title:
    try:
        return library.load(tid)
    except (FileNotFoundError, ValueError, OSError, ValidationError, json.JSONDecodeError):
        raise HTTPException(404, "title not found")


def _natural_key(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


# ── Projects ─────────────────────────────────────────────────────────────


@app.get("/api/health")
def health():
    return {"ok": True, "llm_configured": bool(settings.codex_api_key), "model": settings.codex_model}


@app.get("/api/projects")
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


@app.post("/api/projects")
async def create_project(
    files: list[UploadFile] = File(...),
    title: str = Form(""),
    source_lang: str = Form("en"),
    target_lang: str = Form("ru"),
):
    images = [f for f in files if Path(f.filename or "").suffix.lower() in IMAGE_EXT]
    if not images:
        raise HTTPException(400, "Нужны изображения: PNG, JPG или WEBP")
    images.sort(key=lambda f: _natural_key(f.filename or ""))

    pid = uuid.uuid4().hex[:12]
    project = Project(
        id=pid, title=title.strip() or Path(images[0].filename or "Глава").stem,
        source_lang=source_lang, target_lang=target_lang, created_at=time.time(),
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


@app.get("/api/projects/{pid}")
def read_project(pid: str):
    return get_project(pid)


class ProjectPatch(BaseModel):
    title: str | None = None
    characters: list[Character] | None = None
    glossary: dict[str, str] | None = None


@app.patch("/api/projects/{pid}")
def patch_project(pid: str, patch: ProjectPatch):
    p = get_project(pid)
    with store.project_lock(pid):
        for k, v in patch.model_dump(exclude_none=True).items():
            setattr(p, k, getattr(patch, k))
        store.save(p)
    return p


@app.delete("/api/projects/{pid}")
async def delete_project(pid: str):
    await pipeline.stop(pid)  # let the run unwind before the files disappear
    store.delete(pid)
    return {"ok": True}


# ── Pipeline ─────────────────────────────────────────────────────────────


class RunRequest(BaseModel):
    pages: list[int] | None = None
    force: bool = False


@app.post("/api/projects/{pid}/run")
async def run(pid: str, req: RunRequest):
    get_project(pid)
    if not await pipeline.start(pid, req.pages, req.force):
        raise HTTPException(409, "Перевод уже идёт")
    return {"ok": True}


@app.post("/api/projects/{pid}/stop")
async def stop(pid: str):
    await pipeline.stop(pid)
    return {"ok": True}


@app.get("/api/projects/{pid}/events")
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
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            store.bus.unsubscribe(pid, q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ── Titles library ───────────────────────────────────────────────────────


class ChapterIn(BaseModel):
    name: str = ""
    project_id: str | None = None


class TitlePatch(BaseModel):
    name: str | None = None
    author: str | None = None
    description: str | None = None


@app.get("/api/titles")
def list_titles():
    return [
        {
            "id": t.id, "name": t.name, "author": t.author, "description": t.description,
            "chapters": len(t.chapters), "cover": bool(t.cover), "created_at": t.created_at,
        }
        for t in library.list_titles()
    ]


@app.post("/api/titles")
async def create_title(
    name: str = Form(...),
    author: str = Form(""),
    description: str = Form(""),
    cover: UploadFile | None = File(None),
):
    ext = Path(cover.filename or "").suffix.lower() if cover else ""
    data = await cover.read() if cover and ext in IMAGE_EXT else None
    try:
        return library.create(name, author, description, data, ext if data else "")
    except library.LibraryError as e:
        raise HTTPException(400, str(e))


@app.get("/api/titles/{tid}")
def read_title(tid: str):
    try:
        return library.load(tid)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "title not found")


@app.patch("/api/titles/{tid}")
def patch_title(tid: str, patch: TitlePatch):
    try:
        return library.update(tid, **patch.model_dump(exclude_none=True))
    except FileNotFoundError:
        raise HTTPException(404, "title not found")
    except library.LibraryError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/titles/{tid}")
def delete_title(tid: str):
    library.delete(tid)
    return {"ok": True}


@app.get("/api/titles/{tid}/cover")
def title_cover(tid: str):
    try:
        title = library.load(tid)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "title not found")
    path = library.cover_path(title)
    if path is None:
        raise HTTPException(404, "no cover")
    return FileResponse(path, headers={"Cache-Control": "max-age=60"})


@app.post("/api/titles/{tid}/chapters")
def add_chapter(tid: str, payload: ChapterIn):
    try:
        return library.add_chapter(tid, payload.name, payload.project_id)
    except FileNotFoundError:
        raise HTTPException(404, "title not found")


@app.delete("/api/titles/{tid}/chapters/{cid}")
async def delete_chapter(tid: str, cid: str):
    await chapters.stop(tid, cid)
    try:
        removed = library.remove_chapter(tid, cid)
    except FileNotFoundError:
        raise HTTPException(404, "title not found")
    if not removed:
        raise HTTPException(404, "chapter not found")
    return {"ok": True}


# ── MangaDex chapters ────────────────────────────────────────────────────


class ImportIn(BaseModel):
    url: str


class MDChapterIn(BaseModel):
    name: str = ""
    number: str = ""
    language: str = ""
    force: bool = False


@app.post("/api/titles/import")
async def import_title(payload: ImportIn):
    try:
        return await chapters.import_from_url(payload.url)
    except mangadex.MangaDexError as e:
        raise HTTPException(400, str(e))


@app.get("/api/titles/{tid}/md-chapters")
async def md_chapters(tid: str):
    title = get_title(tid)
    if not title.mangadex_id:
        return []
    try:
        return await chapters.remote_chapters(title)
    except mangadex.MangaDexError as e:
        raise HTTPException(502, str(e))


@app.post("/api/titles/{tid}/md-chapters/{mcid}/translate")
async def translate_md_chapter(tid: str, mcid: str, payload: MDChapterIn):
    title = get_title(tid)
    chapter = chapters.ensure_chapter(title, mcid, payload.name, payload.number, payload.language)
    if not await chapters.start(tid, chapter.id, force=payload.force):
        raise HTTPException(409, "Глава уже переводится")
    return {"ok": True, "chapter_id": chapter.id}


@app.post("/api/titles/{tid}/chapters/{cid}/stop")
async def stop_chapter(tid: str, cid: str):
    get_title(tid)
    await chapters.stop(tid, cid)
    return {"ok": True}


@app.post("/api/titles/{tid}/chapters/{cid}/pdf")
async def build_chapter_pdf(tid: str, cid: str):
    # Must be async: start_pdf schedules the build with asyncio.create_task,
    # which needs a running loop (a sync endpoint runs in a worker thread).
    get_title(tid)
    try:
        job_id = chapters.start_pdf(tid, cid)
    except chapters.PageMissing as e:
        raise HTTPException(409, str(e))
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "chapter not found")
    return {"job_id": job_id}


@app.get("/api/titles/{tid}/chapters/{cid}/pdf/{job_id}")
def chapter_pdf_status(tid: str, cid: str, job_id: str):
    get_title(tid)
    try:
        job = chapters.pdf_job(job_id)
    except chapters.PageMissing as e:
        raise HTTPException(404, str(e))
    if job["title_id"] != tid or job["chapter_id"] != cid:
        raise HTTPException(404, "PDF не найден")
    return {
        "status": job["status"], "done": job["done"], "total": job["total"],
        "error": job["error"], "filename": job["filename"],
    }


@app.get("/api/titles/{tid}/chapters/{cid}/pdf/{job_id}/file")
def chapter_pdf_file(tid: str, cid: str, job_id: str):
    try:
        job = chapters.pdf_job(job_id)
    except chapters.PageMissing as e:
        raise HTTPException(404, str(e))
    path = job.get("path")
    if job["status"] != "ready" or not path or not Path(path).exists():
        raise HTTPException(404, "PDF не готов или уже удалён")
    return FileResponse(path, media_type="application/pdf", filename=job["filename"])


@app.get("/api/titles/{tid}/chapters/{cid}/progress")
def chapter_progress(tid: str, cid: str):
    title = get_title(tid)
    try:
        return chapters.status_summary(title, cid)
    except ValueError:
        raise HTTPException(404, "chapter not found")


@app.get("/api/titles/{tid}/chapters/{cid}")
def chapter_detail(tid: str, cid: str):
    title = get_title(tid)
    try:
        return chapters.status_summary(title, cid)
    except ValueError:
        raise HTTPException(404, "chapter not found")


@app.get("/api/titles/{tid}/chapters/{cid}/pages/{index}/{variant}")
async def chapter_page(tid: str, cid: str, index: int, variant: str):
    try:
        data, mime = await chapters.render_page(tid, cid, index, variant)
    except chapters.PageChanged as e:
        raise HTTPException(409, str(e))
    except chapters.PageMissing as e:
        raise HTTPException(404, str(e))
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "chapter not found")
    except mangadex.MangaDexError as e:
        raise HTTPException(502, str(e))
    return Response(data, media_type=mime, headers={"Cache-Control": "no-cache"})


# ── Pages and regions ────────────────────────────────────────────────────


def get_page(p: Project, index: int) -> Page:
    if not 0 <= index < len(p.pages):
        raise HTTPException(404, "page not found")
    return p.pages[index]


@app.get("/api/projects/{pid}/pages/{index}/{variant}")
def page_image(pid: str, index: int, variant: str):
    p = get_project(pid)
    page = get_page(p, index)

    if variant in ("detected", "annotated"):
        img = store.read_image(store.page_path(pid, page.file))
        img = annotate(img, page, show_text=variant == "annotated")
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            raise HTTPException(500, "cannot encode preview")
        return Response(
            content=buf.tobytes(), media_type="image/jpeg",
            headers={"Cache-Control": "no-cache"},
        )

    if variant == "clean":
        path = store.clean_path(pid, index)
        if not path.exists():
            path = store.page_path(pid, page.file)
    elif variant == "translated":
        path = store.final_path(pid, index)
        if not path.exists():
            path = store.clean_path(pid, index)
            if not path.exists():
                path = store.page_path(pid, page.file)
    elif variant == "original":
        path = store.page_path(pid, page.file)
    else:
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


class RegionPatch(BaseModel):
    translation: str | None = None
    source: str | None = None
    speaker: str | None = None
    gender: Gender | None = None
    addressee_gender: Gender | None = None
    kind: Kind | None = None


@app.patch("/api/projects/{pid}/pages/{index}/regions/{rid}")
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
    return region


# ── Frontend (production build) ──────────────────────────────────────────

DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


class NoCacheStatic(StaticFiles):
    """The SPA is served without a build step: never let the browser keep an
    old app.js after the server is restarted with new code."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if path.endswith((".html", ".js", ".css")) or not path:
            response.headers["Cache-Control"] = "no-store"
        return response


if DIST.exists():
    app.mount("/", NoCacheStatic(directory=DIST, html=True), name="frontend")
