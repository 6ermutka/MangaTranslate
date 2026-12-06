"""MangaDex-backed chapters.

Nothing translated is stored as an image: each page keeps the sha256 of the
source picture and its translated regions. When a reader opens the chapter the
page is downloaded again, checked against the stored hash and re-rendered on
the fly, so the only thing on disk stays a small JSON.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import tempfile
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from . import cleaner, detector, library, mangadex, typesetter
from .config import settings
from .models import Chapter, Page, Project, Region
from .translator import recognize_and_translate_page

log = logging.getLogger("chapters")

_jobs: dict[tuple[str, str], asyncio.Task] = {}
_url_cache: dict[tuple[str, str], tuple[float, list[str]]] = {}
_bytes_cache: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
_BYTES_CACHE_MAX = 12
_URL_TTL = 600.0


class PageMissing(RuntimeError):
    pass


class PageChanged(RuntimeError):
    pass


# ── Helpers ──────────────────────────────────────────────────────────────


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _decode(data: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise PageMissing("не удалось прочитать страницу")
    return img


def _detect_regions(img: np.ndarray, source_lang: str) -> list[Region]:
    dets = detector.detect(img)
    regions = detector.text_regions(dets, rtl=source_lang == "ja")
    return [
        Region(id=i + 1, box=r.box, bubble=r.bubble, kind="narration" if r.free else "speech")
        for i, r in enumerate(regions)
    ]


def _find(title, cid: str) -> Chapter:
    for chapter in title.chapters:
        if chapter.id == cid:
            return chapter
    raise ValueError("chapter not found")


def _save(title, chapter: Chapter | None = None) -> None:
    """Persist just our chapter, merged into the title as it is on disk.

    Several chapter jobs run at once and each holds its own snapshot; writing
    the whole snapshot back would erase chapters (and page progress) saved by
    the others.
    """
    if chapter is None:
        library.save(title)
        return
    library.save_chapter(title.id, chapter)


def _remember_bytes(key: str, digest: str, data: bytes) -> None:
    _bytes_cache[key] = (digest, data)
    _bytes_cache.move_to_end(key)
    while len(_bytes_cache) > _BYTES_CACHE_MAX:
        _bytes_cache.popitem(last=False)


# ── Import from MangaDex ─────────────────────────────────────────────────


async def import_from_url(url: str):
    mid = mangadex.parse_id(url)
    info = await mangadex.title_info(mid)
    title = library.create(
        info["name"], info["author"], info["description"],
        info["cover_bytes"], info["cover_ext"],
    )
    title.mangadex_id = mid
    title.source_lang = mangadex.settings.mangadex_lang
    return library.save(title)


async def remote_chapters(title) -> list[dict[str, Any]]:
    """Every chapter available on MangaDex, annotated with local progress.

    Falls back when the preferred language has nothing usable: first to
    external-only chapters (Manga Plus and the like, which cannot be
    translated but must be shown), then to every other language.
    """
    if not title.mangadex_id:
        return []
    lang = title.source_lang
    remote = await mangadex.chapter_list(title.mangadex_id, lang)
    if not remote:
        external = await mangadex.chapter_list(title.mangadex_id, lang, include_external=True)
        if external:
            remote = external
        elif lang:
            remote = await mangadex.chapter_list(title.mangadex_id, None)
    local = {c.mangadex_id: c for c in title.chapters if c.mangadex_id}
    out: list[dict[str, Any]] = []
    for rc in remote:
        lc = local.get(rc["id"])
        done = sum(1 for p in lc.pages if p.status == "translated") if lc else 0
        total = len(lc.pages) if lc and lc.pages else rc.get("pages", 0)
        out.append(
            {
                **rc,
                "local_id": lc.id if lc else None,
                "status": lc.status if lc else "new",
                "translated_pages": done,
                "total_pages": total,
                "error": lc.error if lc else None,
            }
        )
    return out


def ensure_chapter(title, mangadex_id: str, name: str = "", number: str = "", language: str = "") -> Chapter:
    for chapter in title.chapters:
        if chapter.mangadex_id == mangadex_id:
            return chapter
    chapter = library.add_chapter(
        title.id,
        name or (f"Глава {number}".strip() if number else "Глава"),
        mangadex_id=mangadex_id,
        number=number,
        language=language or title.source_lang,
    )
    title = library.load(title.id)
    return _find(title, chapter.id)


def status_summary(title, cid: str) -> dict[str, Any]:
    chapter = _find(title, cid)
    done = sum(1 for p in chapter.pages if p.status == "translated")
    total = chapter.total_pages or len(chapter.pages)
    return {
        "chapter_id": chapter.id,
        "status": chapter.status,
        "done": done,
        "total": total,
        "error": chapter.error,
        "running": is_running(title.id, chapter.id),
    }


# ── Translation job ──────────────────────────────────────────────────────


def is_running(tid: str, cid: str) -> bool:
    task = _jobs.get((tid, cid))
    return bool(task and not task.done())


async def start(tid: str, cid: str, force: bool = False) -> bool:
    if is_running(tid, cid):
        return False
    _jobs[(tid, cid)] = asyncio.create_task(_run(tid, cid, force), name=f"chapter:{tid}:{cid}")
    return True


async def stop(tid: str, cid: str) -> None:
    import contextlib

    task = _jobs.pop((tid, cid), None)
    if task is None or task.done():
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


async def _run(tid: str, cid: str, force: bool = False) -> None:
    title = library.load(tid)
    chapter = _find(title, cid)
    tag = f"{title.name} · {chapter.name}"
    if not chapter.mangadex_id:
        chapter.status = "error"
        chapter.error = "У главы нет id MangaDex"
        _save(title, chapter)
        return

    chapter.status = "translating"
    chapter.error = None
    _save(title, chapter)
    started = time.monotonic()
    try:
        urls = await mangadex.chapter_pages(chapter.mangadex_id)
        total = len(urls)
        chapter.total_pages = total
        while len(chapter.pages) < total:
            chapter.pages.append(Page(index=len(chapter.pages), file="", width=0, height=0))
        chapter.pages = chapter.pages[:total]
        _save(title, chapter)
        log.info("%s: начинаю перевод — страниц %d", tag, total)

        project = Project(
            id=title.id, title=title.name, source_lang=title.source_lang,
            created_at=title.created_at, pages=chapter.pages,
        )

        workers = max(1, min(settings.chapter_workers, total or 1))
        if workers > 1:
            log.info("%s: параллельно %d страниц", tag, workers)
        sem = asyncio.Semaphore(workers)
        failed: list[int] = []

        async def worker(index: int) -> None:
            page = chapter.pages[index]
            async with sem:
                try:
                    await _translate_page(
                        tag, title, project, chapter, index, total, urls[index], page, force,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # one bad page must not kill the chapter
                    failed.append(index)
                    page.status = "error"
                    page.error = f"{type(e).__name__}: {str(e)[:300]}"
                    _save(title, chapter)
                    log.warning(
                        "%s · стр %d/%d: ошибка — %s: %s",
                        tag, index + 1, total, type(e).__name__, str(e)[:200],
                    )

        await asyncio.gather(*(worker(i) for i in range(total)))

        elapsed = time.monotonic() - started
        done = sum(1 for p in chapter.pages if p.status == "translated")
        if failed:
            chapter.status = "error"
            chapter.error = f"{len(failed)} из {total} страниц не удалось перевести"
            log.warning(
                "%s: готово %d/%d за %s, ошибок %d (страницы %s)",
                tag, done, total, _secs(elapsed), len(failed),
                ", ".join(str(i + 1) for i in sorted(failed)[:20]),
            )
        else:
            chapter.status = "translated"
            log.info("%s: переведена — %d/%d страниц за %s", tag, done, total, _secs(elapsed))
    except asyncio.CancelledError:
        chapter.status = "new"
        done = sum(1 for p in chapter.pages if p.status == "translated")
        log.info(
            "%s: перевод остановлен — готово %d/%d за %s",
            tag, done, chapter.total_pages, _secs(time.monotonic() - started),
        )
        raise
    except Exception as e:
        log.exception("chapter %s/%s failed", tid, cid)
        chapter.status = "error"
        chapter.error = f"{type(e).__name__}: {str(e)[:300]}"
    finally:
        _save(title, chapter)


def _secs(value: float) -> str:
    return f"{value:.1f}с" if value < 10 else f"{value:.0f}с"


async def _translate_page(
    tag: str, title, project: Project, chapter: Chapter,
    index: int, total: int, url: str, page: Page, force: bool,
) -> None:
    pos = f"стр {index + 1}/{total}"
    if not force and page.status == "translated" and page.regions:
        log.info("%s · %s: уже переведена, пропускаю", tag, pos)
        return

    started = time.monotonic()
    data = await mangadex.download(url)
    page.image_hash = _sha(data)
    img = await asyncio.to_thread(_decode, data)
    page.width, page.height = int(img.shape[1]), int(img.shape[0])
    last = time.monotonic()
    log.info(
        "%s · %s: скачал %d КБ (%dx%d) за %s",
        tag, pos, len(data) // 1024, page.width, page.height, _secs(last - started),
    )

    page.regions = await asyncio.to_thread(_detect_regions, img, title.source_lang)
    page.status = "detected"
    _save(title, chapter)
    now = time.monotonic()
    log.info("%s · %s: детекция — %d регионов за %s", tag, pos, len(page.regions), _secs(now - last))
    last = now

    # One vision request reads the page and translates it, so a page costs one
    # LLM round-trip instead of two.
    await recognize_and_translate_page(project, page, img)
    page.status = "translated"
    page.error = None
    _save(title, chapter)
    now = time.monotonic()
    recognized = sum(1 for r in page.regions if (r.source or "").strip())
    translated = sum(1 for r in page.regions if (r.translation or "").strip())
    log.info(
        "%s · %s: распознано %d/%d, переведено %d реплик за %s — страница готова за %s",
        tag, pos, recognized, len(page.regions), translated,
        _secs(now - last), _secs(now - started),
    )


# ── On-demand rendering ──────────────────────────────────────────────────


async def _page_urls(title, chapter: Chapter) -> list[str]:
    key = (title.id, chapter.id)
    cached = _url_cache.get(key)
    if cached and time.time() - cached[0] < _URL_TTL:
        return cached[1]
    urls = await mangadex.chapter_pages(chapter.mangadex_id)
    _url_cache[key] = (time.time(), urls)
    return urls


async def fetch_page(title, chapter: Chapter, index: int) -> tuple[str, bytes]:
    """Download one page and verify it still matches the stored hash."""
    urls = await _page_urls(title, chapter)
    if not 0 <= index < len(urls):
        raise PageMissing("нет такой страницы")
    key = f"{chapter.id}:{index}"
    cached = _bytes_cache.get(key)
    if cached:
        _bytes_cache.move_to_end(key)
        digest, data = cached
    else:
        data = await mangadex.download(urls[index])
        digest = _sha(data)
        _remember_bytes(key, digest, data)

    stored = chapter.pages[index].image_hash if index < len(chapter.pages) else ""
    if stored and stored != digest:
        raise PageChanged("страница на MangaDex изменилась с момента перевода")
    return digest, data


def _mime(data: bytes) -> str:
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


async def render_page(tid: str, cid: str, index: int, variant: str) -> tuple[bytes, str]:
    title = library.load(tid)
    chapter = _find(title, cid)
    if not chapter.mangadex_id:
        raise PageMissing("глава не привязана к MangaDex")

    digest, data = await fetch_page(title, chapter, index)
    if variant == "original":
        return data, _mime(data)

    img = await asyncio.to_thread(_decode, data)
    page = chapter.pages[index] if index < len(chapter.pages) else Page(index=index, file="", width=0, height=0)

    if variant == "detected":
        out = await asyncio.to_thread(_annotate, img, page, False)
    elif variant == "annotated":
        out = await asyncio.to_thread(_annotate, img, page, True)
    elif variant == "clean":
        out = await asyncio.to_thread(cleaner.clean_page, img, page.regions)
    elif variant == "translated":
        cleaned = await asyncio.to_thread(cleaner.clean_page, img, page.regions)
        out = await asyncio.to_thread(typesetter.render_page, cleaned, page.regions)
    else:
        raise PageMissing("неизвестный вариант страницы")

    ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise PageMissing("не удалось закодировать страницу")
    return buf.tobytes(), "image/jpeg"


def _annotate(img, page, show_text: bool):
    from .translator import annotate

    return annotate(img, page, show_text=show_text)


# ── PDF of a finished chapter ────────────────────────────────────────────
#
# The PDF is built on demand in the system temp directory and removed five
# minutes after it is ready: nothing about it is part of the library.

PDF_TTL = 300.0
_pdf_jobs: dict[str, dict[str, Any]] = {}


def _pdf_name(title_name: str, chapter_name: str) -> str:
    raw = f"{title_name} — {chapter_name}"
    clean = re.sub(r"[^\w\s.()—–-]+", "", raw, flags=re.UNICODE).strip() or "chapter"
    return f"{clean[:120]}.pdf"


def _pil_page(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGB")


def _write_pdf(pages: list[Image.Image], path: Path) -> None:
    first, rest = pages[0], pages[1:]
    first.save(path, "PDF", save_all=True, append_images=rest, resolution=150.0)


def start_pdf(tid: str, cid: str) -> str:
    title = library.load(tid)
    chapter = _find(title, cid)
    if not chapter.mangadex_id:
        raise PageMissing("глава не привязана к MangaDex")
    done = sum(1 for p in chapter.pages if p.status == "translated")
    total = chapter.total_pages or len(chapter.pages)
    if not total or done < total:
        raise PageMissing("глава переведена не полностью")

    job_id = uuid.uuid4().hex[:12]
    _pdf_jobs[job_id] = {
        "id": job_id, "title_id": tid, "chapter_id": cid,
        "status": "building", "done": 0, "total": total,
        "error": None, "path": None,
        "filename": _pdf_name(title.name, chapter.name),
    }
    asyncio.create_task(_build_pdf(job_id), name=f"pdf:{tid}:{cid}")
    return job_id


def pdf_job(job_id: str) -> dict[str, Any]:
    job = _pdf_jobs.get(job_id)
    if not job:
        raise PageMissing("PDF не найден или уже удалён")
    return job


def _drop_pdf(job_id: str) -> None:
    job = _pdf_jobs.pop(job_id, None)
    if job and job.get("path"):
        Path(job["path"]).unlink(missing_ok=True)


async def _build_pdf(job_id: str) -> None:
    job = _pdf_jobs[job_id]
    tag = job["filename"]
    started = time.monotonic()
    try:
        pages: list[Image.Image] = []
        for i in range(job["total"]):
            data, _ = await render_page(job["title_id"], job["chapter_id"], i, "translated")
            pages.append(await asyncio.to_thread(_pil_page, data))
            job["done"] = i + 1
            log.info("PDF %s: страница %d/%d", tag, i + 1, job["total"])

        fd, tmp = tempfile.mkstemp(prefix="mangatranslate-", suffix=".pdf")
        Path(tmp).unlink(missing_ok=True)
        await asyncio.to_thread(_write_pdf, pages, Path(tmp))
        job["path"] = tmp
        job["status"] = "ready"
        log.info(
            "PDF %s готов: %d страниц, %d МБ за %s",
            tag, job["total"], Path(tmp).stat().st_size // (1024 * 1024), _secs(time.monotonic() - started),
        )
        await asyncio.sleep(PDF_TTL)
        _drop_pdf(job_id)
        log.info("PDF %s удалён по таймауту", tag)
    except asyncio.CancelledError:
        _drop_pdf(job_id)
        raise
    except Exception as e:
        log.exception("PDF %s failed", tag)
        job["status"] = "error"
        job["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        asyncio.get_running_loop().call_later(PDF_TTL, _drop_pdf, job_id)
