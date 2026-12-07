"""Chapter pipeline: detect every page first (fast, local), then translate
pages in order so each one carries the memory of the previous ones, then
clean and typeset.

A page that fails a stage is parked with status "error" and skipped for the
rest of the run — it never slides into the next stage pretending to be done.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from . import cleaner, detector, prefs, store, typesetter, usage
from .models import Page, PageStatus, Project, Region
from .translator import recognize_page, translate_regions

log = logging.getLogger("pipeline")
_tasks: dict[str, asyncio.Task] = {}
STAGE_RANK = {"new": 0, "detected": 1, "recognized": 2, "cleaned": 3, "translated": 4}


def _log(pid: str, text: str, level: str = "info") -> None:
    """Mirror a progress line to the server log and to the UI log panel."""
    log.log(logging.WARNING if level == "warn" else logging.ERROR if level == "error" else logging.INFO, text)
    store.bus.publish(pid, {"type": "log", "level": level, "text": text, "ts": time.time()})


def _ms(started: float) -> str:
    return f"{int((time.monotonic() - started) * 1000)} мс"


def _rank(page: Page) -> int:
    return STAGE_RANK.get(page.status, -1)


def is_running(pid: str) -> bool:
    t = _tasks.get(pid)
    return bool(t and not t.done())


async def start(pid: str, pages: list[int] | None = None, force: bool = False) -> bool:
    if is_running(pid):
        return False
    task = asyncio.create_task(_run(pid, pages, force), name=f"pipeline:{pid}")
    _tasks[pid] = task
    return True


async def stop(pid: str) -> None:
    """Cancel the run and wait for it to unwind, so nothing is written afterwards."""
    t = _tasks.pop(pid, None)
    if t is None or t.done():
        return
    t.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await t


def _detect_regions(img, project: Project) -> list[Region]:
    dets = detector.detect(img)
    regions = detector.text_regions(dets, rtl=project.source_lang == "ja")
    return [
        Region(id=i + 1, box=r.box, bubble=r.bubble, kind="narration" if r.free else "speech")
        for i, r in enumerate(regions)
    ]


def _clean(project: Project, page: Page) -> None:
    img = store.read_image(store.page_path(project.id, page.file))
    store.write_png(store.clean_path(project.id, page.index), cleaner.clean_page(img, page.regions))


def _render(project: Project, page: Page) -> None:
    clean = store.clean_path(project.id, page.index)
    path = clean if clean.exists() else store.page_path(project.id, page.file)
    img = store.read_image(path)
    out = store.final_path(project.id, page.index)
    store.write_png(out, typesetter.render_page(img, page.regions, project.target_lang))


def _fail(project: Project, page: Page, exc: Exception) -> None:
    page.status = "error"
    page.error = f"{type(exc).__name__}: {str(exc)[:300]}"
    with store.project_lock(project.id):
        store.save(project, changed_page_index=page.index)


def _done(project: Project, page: Page, status: PageStatus) -> None:
    page.status = status
    page.error = None
    with store.project_lock(project.id):
        store.save(project, changed_page_index=page.index)


async def _run(pid: str, pages: list[int] | None, force: bool) -> None:
    usage.scope.set(f"project:{pid}")
    project = store.load(pid)
    with store.project_lock(pid):
        # The language from the settings applies to every new translation. A
        # partly translated project keeps its language unless it is redone.
        if force or not any(p.status == "translated" for p in project.pages):
            project.target_lang = prefs.target_lang()
        project.running = True
        store.save(project)
    failed: set[int] = set()
    try:
        targets = [p for p in project.pages if pages is None or p.index in pages]
        started_all = time.monotonic()
        _log(pid, f"Запуск обработки: страниц — {len(targets)}")

        # Step 1: Detect bubbles and text boxes
        log.info("detection phase: %d pages", len(targets))
        for page in targets:
            if not (force or (page.status in ("new", "error") and not page.regions)):
                continue
            try:
                _log(pid, f"Стр. {page.index + 1}: детекция баблов…")
                t0 = time.monotonic()
                img = await asyncio.to_thread(
                    store.read_image, store.page_path(pid, page.file)
                )
                regions = await asyncio.to_thread(_detect_regions, img, project)
                with store.project_lock(pid):
                    page.regions = regions
                _done(project, page, "detected")
                _log(pid, f"Стр. {page.index + 1}: найдено {len(regions)} регионов за {_ms(t0)}")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception("detection failed on page %s", page.index)
                failed.add(page.index)
                _fail(project, page, e)
                _log(pid, f"Стр. {page.index + 1}: ошибка детекции — {e}", "error")

        # Step 2: Recognize text (vision)
        log.info("recognition phase")
        for page in targets:
            if page.index in failed or not (force or _rank(page) < 2):
                continue
            try:
                img = await asyncio.to_thread(
                    store.read_image, store.page_path(pid, page.file)
                )
                _log(pid, f"Стр. {page.index + 1}: распознавание — отправляю запрос…")
                t0 = time.monotonic()
                await recognize_page(project, page, img)
                _done(project, page, "recognized")
                got = sum(1 for r in page.regions if r.source)
                _log(pid, f"Стр. {page.index + 1}: ответ за {_ms(t0)}, распознано фрагментов — {got}")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception("recognition failed on page %s", page.index)
                failed.add(page.index)
                _fail(project, page, e)
                _log(pid, f"Стр. {page.index + 1}: ошибка распознавания — {e}", "error")

        # Step 3: Clean the original lettering
        log.info("cleaning phase")
        for page in targets:
            if page.index in failed or not (force or _rank(page) < 3):
                continue
            try:
                _log(pid, f"Стр. {page.index + 1}: очистка баблов…")
                t0 = time.monotonic()
                await asyncio.to_thread(_clean, project, page)
                _done(project, page, "cleaned")
                _log(pid, f"Стр. {page.index + 1}: очищено за {_ms(t0)}")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception("cleaning failed on page %s", page.index)
                failed.add(page.index)
                _fail(project, page, e)
                _log(pid, f"Стр. {page.index + 1}: ошибка очистки — {e}", "error")

        # Step 4: Translate and typeset
        log.info("translation phase")
        for page in targets:
            if page.index in failed or not (force or _rank(page) < 4):
                continue
            try:
                _log(pid, f"Стр. {page.index + 1}: перевод — отправляю запрос…")
                t0 = time.monotonic()
                await translate_regions(project, page)
                _log(pid, f"Стр. {page.index + 1}: ответ за {_ms(t0)}, вписываю текст…")
                t1 = time.monotonic()
                await asyncio.to_thread(_render, project, page)
                _done(project, page, "translated")
                _log(pid, f"Стр. {page.index + 1}: готово за {_ms(t1)} (вёрстка)")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception("translation failed on page %s", page.index)
                failed.add(page.index)
                _fail(project, page, e)
                _log(pid, f"Стр. {page.index + 1}: ошибка перевода — {e}", "error")

        if failed:
            store.bus.publish(pid, {
                "type": "error",
                "message": f"Не обработано страниц: {len(failed)} — см. сообщение на странице",
                "pages": sorted(failed),
            })
            _log(pid, f"Готово с ошибками: {len(failed)} стр. за {_ms(started_all)}", "warn")
        else:
            _log(pid, f"Все страницы готовы за {_ms(started_all)}")
        spent = usage.by_scope(f"project:{pid}").get(f"project:{pid}")
        if spent:
            _log(pid, f"Расход проекта: {spent['tokens']:,} токенов, {spent['requests']} запросов, "
                      f"с учётом множителя модели — {spent['cost']:,.0f}".replace(",", " "))
            store.bus.publish(pid, {"type": "usage", "usage": spent})
    except asyncio.CancelledError:
        _log(pid, "Обработка остановлена", "warn")
        raise
    except Exception as e:
        log.exception("pipeline crashed for %s", pid)
        store.bus.publish(pid, {"type": "error", "message": f"{type(e).__name__}: {e}"})
        _log(pid, f"Сбой обработки — {e}", "error")
    finally:
        project.running = False
        with store.project_lock(pid):
            store.save(project)
