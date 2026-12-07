"""Titles library, MangaDex import, chapter translation, reader and PDF."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from .. import chapters, library, mangadex
from ..models import Character, Gender
from .deps import IMAGE_EXT, get_title, not_found

router = APIRouter(prefix="/api/titles", tags=["titles"])


class ChapterIn(BaseModel):
    name: str = ""
    project_id: str | None = None


class TitlePatch(BaseModel):
    name: str | None = None
    author: str | None = None
    description: str | None = None
    glossary: dict[str, str] | None = None


class CharacterIn(BaseModel):
    name: str
    gender: Gender = "unknown"
    notes: str = ""



class ImportIn(BaseModel):
    url: str


class MDChapterIn(BaseModel):
    name: str = ""
    number: str = ""
    language: str = ""
    force: bool = False


@router.get("")
def list_titles():
    return [
        {
            "id": t.id, "name": t.name, "author": t.author, "description": t.description,
            "chapters": len(t.chapters), "cover": bool(t.cover), "created_at": t.created_at,
        }
        for t in library.list_titles()
    ]


@router.post("")
async def create_title(
    name: str = Form(...),
    author: str = Form(""),
    description: str = Form(""),
    cover: UploadFile | None = File(None),
):
    ext = Path(cover.filename or "").suffix.lower() if cover else ""
    data = await cover.read() if cover and ext in IMAGE_EXT else None
    return library.create(name, author, description, data, ext if data else "")


# Declared before "/{tid}" routes so "import" is never read as a title id.
@router.post("/import")
async def import_title(payload: ImportIn):
    try:
        return await chapters.import_from_url(payload.url)
    except mangadex.MangaDexError as e:  # a bad link is the user's input, not a gateway error
        raise HTTPException(400, str(e))


@router.get("/{tid}")
def read_title(tid: str):
    return get_title(tid)


@router.patch("/{tid}")
def patch_title(tid: str, patch: TitlePatch):
    with not_found("title not found", FileNotFoundError):
        return library.update(tid, **patch.model_dump(exclude_none=True))


@router.delete("/{tid}")
def delete_title(tid: str):
    library.delete(tid)
    return {"ok": True}


@router.get("/{tid}/cover")
def title_cover(tid: str):
    path = library.cover_path(get_title(tid))
    if path is None:
        raise HTTPException(404, "no cover")
    return FileResponse(path, headers={"Cache-Control": "max-age=60"})


@router.post("/{tid}/chapters")
def add_chapter(tid: str, payload: ChapterIn):
    with not_found("title not found", FileNotFoundError):
        return library.add_chapter(tid, payload.name, payload.project_id)


@router.delete("/{tid}/chapters/{cid}")
async def delete_chapter(tid: str, cid: str):
    await chapters.stop(tid, cid)
    with not_found("title not found", FileNotFoundError):
        removed = library.remove_chapter(tid, cid)
    if not removed:
        raise HTTPException(404, "chapter not found")
    return {"ok": True}


# ── MangaDex chapters ────────────────────────────────────────────────────


@router.get("/{tid}/md-chapters")
async def md_chapters(tid: str, lang: str | None = None, refresh: bool = False):
    """Chapters in one language plus the list of languages the title has."""
    return await chapters.remote_chapters(get_title(tid), lang, refresh)


@router.post("/{tid}/md-chapters/{mcid}/translate")
async def translate_md_chapter(tid: str, mcid: str, payload: MDChapterIn):
    title = get_title(tid)
    chapter = chapters.ensure_chapter(title, mcid, payload.name, payload.number, payload.language)
    if not await chapters.start(tid, chapter.id, force=payload.force):
        raise HTTPException(409, "Глава уже переводится")
    return {"ok": True, "chapter_id": chapter.id}


@router.put("/{tid}/characters")
def set_characters(tid: str, payload: list[CharacterIn]):
    """Replace the character memory (the UI edits genders and drops mistakes)."""
    with not_found("title not found", FileNotFoundError):
        return library.set_characters(tid, [Character(**c.model_dump()) for c in payload])


@router.post("/{tid}/chapters/{cid}/stop")
async def stop_chapter(tid: str, cid: str):
    get_title(tid)
    await chapters.stop(tid, cid)
    return {"ok": True}


@router.get("/{tid}/chapters/{cid}")
@router.get("/{tid}/chapters/{cid}/progress")
def chapter_detail(tid: str, cid: str):
    title = get_title(tid)
    with not_found("chapter not found", ValueError):
        return chapters.status_summary(title, cid)


class RegionEdit(BaseModel):
    translation: str


@router.get("/{tid}/chapters/{cid}/pages/{index}/regions")
def chapter_page_regions(tid: str, cid: str, index: int):
    with not_found("chapter not found"):
        page = chapters.page_of(get_title(tid), cid, index)
    return {"width": page.width, "height": page.height, "status": page.status, "regions": page.regions}


@router.patch("/{tid}/chapters/{cid}/pages/{index}/regions/{rid}")
def patch_chapter_region(tid: str, cid: str, index: int, rid: int, payload: RegionEdit):
    """Fix one bubble by hand. Chapter pages are drawn on the fly, so the
    next request for the page already shows the new text."""
    with not_found("chapter not found"):
        return chapters.edit_region(tid, cid, index, rid, payload.translation)


@router.get("/{tid}/chapters/{cid}/pages/{index}/{variant}")
async def chapter_page(tid: str, cid: str, index: int, variant: str):
    with not_found("chapter not found"):
        data, mime = await chapters.render_page(tid, cid, index, variant)
    return Response(data, media_type=mime, headers={"Cache-Control": "no-cache"})


# ── PDF ──────────────────────────────────────────────────────────────────


@router.post("/{tid}/chapters/{cid}/pdf")
async def build_chapter_pdf(tid: str, cid: str):
    # Must be async: start_pdf schedules the build with asyncio.create_task,
    # which needs a running loop (a sync endpoint runs in a worker thread).
    get_title(tid)
    try:
        with not_found("chapter not found"):
            job_id = chapters.start_pdf(tid, cid)
    except chapters.PageMissing as e:  # here it means "not fully translated yet"
        raise HTTPException(409, str(e))
    return {"job_id": job_id}


def _job(tid: str, cid: str, job_id: str) -> dict:
    job = chapters.pdf_job(job_id)
    if job["title_id"] != tid or job["chapter_id"] != cid:
        raise HTTPException(404, "PDF не найден")
    return job


@router.get("/{tid}/chapters/{cid}/pdf/{job_id}")
def chapter_pdf_status(tid: str, cid: str, job_id: str):
    job = _job(tid, cid, job_id)
    return {
        "status": job["status"], "done": job["done"], "total": job["total"],
        "error": job["error"], "filename": job["filename"],
    }


@router.get("/{tid}/chapters/{cid}/pdf/{job_id}/file")
def chapter_pdf_file(tid: str, cid: str, job_id: str):
    job = _job(tid, cid, job_id)
    path = job.get("path")
    if job["status"] != "ready" or not path or not Path(path).exists():
        raise HTTPException(404, "PDF не готов или уже удалён")
    return FileResponse(path, media_type="application/pdf", filename=job["filename"])
