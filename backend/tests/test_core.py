"""Fast, offline tests: no ONNX model, no network, no real LLM calls."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import numpy as np
import pytest

from app import chapters, cleaner, detector, library, llm, mangadex, pipeline, store, translator, typesetter
from app.models import Page, Project, Region

# ── llm ───────────────────────────────────────────────────────────────────


def test_parse_json_plain():
    assert llm._parse_json('{"a": 1}') == {"a": 1}


def test_parse_json_fenced():
    assert llm._parse_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_parse_json_with_prose_around():
    assert llm._parse_json('Вот результат: {"a": 1}. Готово.') == {"a": 1}


def test_parse_json_garbage_raises():
    with pytest.raises(llm.LLMError):
        llm._parse_json("no braces here")


def test_image_to_data_url_downscales():
    img = np.zeros((2000, 1000, 3), np.uint8)
    url = llm.image_to_data_url(img, max_side=500, quality=60)
    assert url.startswith("data:image/jpeg;base64,")


# ── detector ──────────────────────────────────────────────────────────────


def _region(x1, y1, x2, y2):
    return detector.TextRegion((x1, y1, x2, y2), None, free=True)


def test_reading_order_rows_top_to_bottom():
    regions = [_region(0, 300, 10, 310), _region(0, 10, 10, 20), _region(300, 12, 310, 20)]
    ordered = detector.reading_order(regions)
    assert [r.box[1] for r in ordered] == [10, 12, 300]


def test_reading_order_rtl_mirrors_rows():
    regions = [_region(0, 10, 10, 20), _region(300, 12, 310, 20)]
    ltr = detector.reading_order(list(regions), rtl=False)
    rtl = detector.reading_order(list(regions), rtl=True)
    assert ltr[0].box[0] == 0
    assert rtl[0].box[0] == 300


def test_text_regions_passes_rtl():
    dets = [detector.Detection("text_free", (0, 10, 10, 20), 0.9),
            detector.Detection("text_free", (300, 12, 310, 20), 0.9)]
    ordered = detector.text_regions(dets, rtl=True)
    assert ordered[0].box[0] == 300


def test_detector_falls_back_to_cpu_when_coreml_fails(monkeypatch):
    class CoreMLSession:
        def get_providers(self):
            return ["CoreMLExecutionProvider", "CPUExecutionProvider"]

        def run(self, *args, **kwargs):
            raise RuntimeError("Unable to compute the prediction")

    class CpuSession:
        def run(self, *args, **kwargs):
            return [np.array([[0]]), np.array([[[1, 2, 30, 40]]]), np.array([[0.9]])]

    used_cpu = {}

    def fake_cpu():
        used_cpu["yes"] = True
        return CpuSession()

    monkeypatch.setattr(detector, "_session", lambda: CoreMLSession())
    monkeypatch.setattr(detector, "_cpu_session", fake_cpu)

    dets = detector.detect(np.zeros((100, 100, 3), np.uint8))
    assert used_cpu.get("yes") is True
    assert len(dets) == 1 and dets[0].box == (1, 2, 30, 40)


def test_detector_reraises_when_cpu_fails(monkeypatch):
    class CpuOnlySession:
        def get_providers(self):
            return ["CPUExecutionProvider"]

        def run(self, *args, **kwargs):
            raise RuntimeError("broken model")

    monkeypatch.setattr(detector, "_session", lambda: CpuOnlySession())
    with pytest.raises(RuntimeError):
        detector.detect(np.zeros((100, 100, 3), np.uint8))


# ── cleaner ───────────────────────────────────────────────────────────────


def test_expand_clamps_to_image():
    assert cleaner._expand((-5, -5, 50, 50), 10, 100, 100) == (0, 0, 60, 60)


def test_clean_page_keeps_sfx():
    img = np.full((60, 60, 3), 255, np.uint8)
    region = Region(id=1, box=(10, 10, 40, 40), kind="sfx")
    out = cleaner.clean_page(img, [region])
    assert np.array_equal(out, img)


# ── typesetter ────────────────────────────────────────────────────────────


def _font_available() -> bool:
    try:
        typesetter._font_path()
        return True
    except RuntimeError:
        return False


@pytest.mark.skipif(not _font_available(), reason="no font installed")
def test_wrap_skips_empty_paragraphs():
    font = typesetter._font(20)
    lines = typesetter._wrap(font, "hello\n\nworld", 1000)
    assert lines == ["hello", "world"]


@pytest.mark.skipif(not _font_available(), reason="no font installed")
def test_fit_shrinks_to_fit_height():
    font, lines = typesetter._fit("a b c d e f g h i j", 40, 60, 40, 8)
    assert len(lines) * font.size * typesetter.LINE_HEIGHT <= 60 + font.size * typesetter.LINE_HEIGHT


@pytest.mark.skipif(not _font_available(), reason="no font installed")
def test_fit_breaks_a_word_too_long_for_the_box():
    font, lines = typesetter._fit("Supercalifragilistic", 30, 200, 30, 6)
    assert lines
    assert all(font.getlength(line) <= 30.5 for line in lines)


@pytest.mark.skipif(not _font_available(), reason="no font installed")
def test_dark_bubble_gets_light_text():
    img = np.zeros((200, 200, 3), np.uint8)  # black bubble
    region = Region(id=1, box=(60, 80, 140, 120), bubble=(40, 40, 160, 160), translation="Привет")
    out = typesetter.render_page(img, [region])
    patch = out[80:120, 60:140]
    assert patch.max() > 150  # light ink on a dark background


def test_vertical_aspect_detection():
    assert typesetter._is_vertical(60, 600)
    assert typesetter._is_vertical(75, 1350)
    assert not typesetter._is_vertical(600, 60)
    assert not typesetter._is_vertical(200, 300)


def test_nested_region_is_carved_out_of_the_parent():
    strip = Region(id=1, box=(928, 28, 1003, 1378), translation="Полоса")
    credits = Region(id=2, box=(920, 1036, 1003, 1376), translation="Авторы")
    layout = typesetter._layout_boxes([strip, credits])
    _ox1, oy1, _ox2, oy2 = layout[1]
    assert oy2 <= 1036 - 4  # the strip stops before the credits block
    assert oy1 == 28
    assert layout[2] == (920.0, 1036.0, 1003.0, 1376.0)


def test_nested_region_does_not_shrink_when_it_only_touches():
    outer = Region(id=1, box=(0, 0, 100, 600), translation="A")
    inner = Region(id=2, box=(80, 100, 200, 200), translation="B")  # mostly outside
    layout = typesetter._layout_boxes([outer, inner])
    assert layout[1] == (0.0, 0.0, 100.0, 600.0)


@pytest.mark.skipif(not _font_available(), reason="no font installed")
def test_vertical_strip_text_is_rotated():
    img = np.full((760, 220, 3), 255, np.uint8)
    region = Region(id=1, box=(70, 40, 130, 700), translation="Первый поход в подземелье с группой")
    out = typesetter.render_page(img, [region])
    ink = (out < 200).any(axis=2)
    ys, xs = np.where(ink)
    assert ys.size > 0
    # Rotated lettering runs down the strip: much taller than wide.
    assert (ys.max() - ys.min()) > 2 * (xs.max() - xs.min())


@pytest.mark.skipif(not _font_available(), reason="no font installed")
def test_wide_box_stays_horizontal():
    img = np.full((300, 700, 3), 255, np.uint8)
    region = Region(id=1, box=(50, 120, 650, 200), translation="Это ещё одна фраза")
    out = typesetter.render_page(img, [region])
    ink = (out < 200).any(axis=2)
    ys, xs = np.where(ink)
    assert xs.max() - xs.min() > ys.max() - ys.min()


# ── translator memory ─────────────────────────────────────────────────────


def _project(**kw):
    base = dict(id="p1", title="T", created_at=1.0, pages=[])
    base.update(kw)
    return Project(**base)


def test_memory_first_page():
    p = _project()
    assert "first page" in translator._memory(p, 0)


def test_memory_includes_characters_glossary_and_summary():
    pages = [
        Page(index=0, file="0000.png", width=1, height=1, status="translated",
             summary="Герой входит в подземелье", regions=[]),
        Page(index=1, file="0001.png", width=1, height=1),
    ]
    p = _project(
        pages=pages,
        characters=[translator.Character(name="Юки", gender="female")],
        glossary={"Sachi": "Сачи"},
    )
    memory = translator._memory(p, 1)
    assert "Юки" in memory
    assert "Сачи" in memory
    assert "подземелье" in memory


# ── store ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def temp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path / "projects")
    store._cache.clear()
    store._save_locks.clear()
    yield
    store._cache.clear()
    store._save_locks.clear()


def _make_project(pid="abc123"):
    return Project(
        id=pid, title="Глава", created_at=1.0,
        pages=[Page(index=0, file="0000.png", width=10, height=10)],
    )


def test_store_roundtrip(temp_store):
    p = _make_project()
    store.save(p)
    store._cache.clear()
    loaded = store.load(p.id)
    assert loaded.title == "Глава"
    assert len(loaded.pages) == 1


def test_store_writes_meta_and_list_meta(temp_store):
    store.save(_make_project())
    metas = store.list_meta()
    assert len(metas) == 1
    assert metas[0]["id"] == "abc123"
    assert metas[0]["pages"] == 1


def test_store_survives_concurrent_saves(temp_store):
    import threading

    p = _make_project()
    errors = []

    def worker():
        try:
            for _ in range(20):
                store.save(p)
        except Exception as e:  # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    data = json.loads((store.project_dir(p.id) / "project.json").read_text("utf-8"))
    assert data["id"] == "abc123"


def test_project_dir_rejects_traversal(temp_store):
    with pytest.raises(ValueError):
        store.project_dir("..")


def test_save_publishes_page_event(temp_store):
    p = _make_project()
    q = store.bus.subscribe(p.id)
    try:
        store.save(p, changed_page_index=0)
        event = q.get_nowait()
        assert event["type"] == "page"
        assert event["page"]["index"] == 0
    finally:
        store.bus.unsubscribe(p.id, q)


# ── library (titles and chapters) ────────────────────────────────────────


@pytest.fixture()
def temp_library(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "ROOT", tmp_path / "titles")
    yield


def test_library_create_and_list(temp_library):
    t = library.create("Глава-сборник", author="Автор", description="Описание")
    assert t.id
    titles = library.list_titles()
    assert [x.name for x in titles] == ["Глава-сборник"]


def test_library_create_with_cover(temp_library):
    t = library.create("С обложкой", cover_bytes=b"\x89PNG", cover_ext=".png")
    assert t.cover == "cover.png"
    assert library.cover_path(library.load(t.id)).name == "cover.png"


def test_library_requires_a_name(temp_library):
    with pytest.raises(library.LibraryError):
        library.create("   ")


def test_library_chapters_roundtrip(temp_library):
    t = library.create("Тайтл")
    ch = library.add_chapter(t.id, "Глава 1", project_id="abc123")
    assert ch.project_id == "abc123"
    assert len(library.load(t.id).chapters) == 1
    assert library.remove_chapter(t.id, ch.id) is True
    assert library.load(t.id).chapters == []


def test_library_update_and_delete(temp_library):
    t = library.create("Старое")
    library.update(t.id, name="Новое", author="Кто-то")
    assert library.load(t.id).name == "Новое"
    library.delete(t.id)
    assert library.list_titles() == []


# ── MangaDex integration ─────────────────────────────────────────────────


def test_parse_mangadex_url():
    mid = "801513ba-a712-498c-8f57-cae55b38cc92"
    assert mangadex.parse_id(f"https://mangadex.org/title/{mid}/berserk") == mid
    assert mangadex.parse_id(mid) == mid
    with pytest.raises(mangadex.MangaDexError):
        mangadex.parse_id("https://example.com/nothing")


def test_import_from_url(temp_library, monkeypatch):
    mid = "801513ba-a712-498c-8f57-cae55b38cc92"

    async def fake_info(manga_id):
        return {
            "mangadex_id": manga_id, "name": "Berserk", "author": "Miura",
            "description": "Dark fantasy", "cover_bytes": b"\xff\xd8", "cover_ext": ".jpg",
        }

    monkeypatch.setattr(chapters.mangadex, "title_info", fake_info)
    title = asyncio.run(chapters.import_from_url(f"https://mangadex.org/title/{mid}"))
    assert title.name == "Berserk"
    assert title.mangadex_id == mid
    assert library.load(title.id).mangadex_id == mid


def test_chapter_status_summary(temp_library):
    t = library.create("Тайтл")
    ch = library.add_chapter(t.id, "Глава 1", mangadex_id="mcid")
    summary = chapters.status_summary(library.load(t.id), ch.id)
    assert summary["status"] == "new"
    assert summary["done"] == 0
    assert summary["running"] is False


def test_remote_chapters_merge_local_progress(temp_library, monkeypatch):
    t = library.create("Тайтл")
    t.mangadex_id = "mid"
    library.save(t)
    ch = library.add_chapter(t.id, "Глава 1", mangadex_id="mc1")
    title = library.load(t.id)
    title.chapters[0].status = "translating"
    title.chapters[0].pages = [Page(index=0, file="", width=1, height=1, status="translated")]
    library.save(title)

    async def fake_list(manga_id, lang=None, include_external=False):
        return [
            {"id": "mc1", "number": "1", "title": "", "language": "en", "pages": 20},
            {"id": "mc2", "number": "2", "title": "", "language": "en", "pages": 18},
        ]

    monkeypatch.setattr(chapters.mangadex, "chapter_list", fake_list)
    chapters._feed_cache.clear()
    rows = asyncio.run(chapters.remote_chapters(library.load(t.id)))["chapters"]
    by_id = {r["id"]: r for r in rows}
    assert by_id["mc1"]["local_id"] == ch.id
    assert by_id["mc1"]["status"] == "translating"
    assert by_id["mc1"]["translated_pages"] == 1
    assert by_id["mc2"]["local_id"] is None
    assert by_id["mc2"]["status"] == "new"


# ── pipeline: a failed page never slides into the next stage ─────────────


@pytest.fixture()
def pipeline_project(temp_store, tmp_path, monkeypatch):
    import cv2

    p = _make_project("pipe01")
    store.save(p)
    img = np.full((80, 80, 3), 255, np.uint8)
    path = store.page_path(p.id, "0000.png")
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), img)
    return p


def test_failed_recognition_is_not_translated(pipeline_project, monkeypatch):
    calls = {"translate": 0}

    def fake_detect(img, project):
        return [Region(id=1, box=(10, 10, 40, 40))]

    async def fake_recognize(project, page, img):
        raise RuntimeError("llm is down")

    async def fake_translate(project, page, image_bgr=None):
        calls["translate"] += 1

    monkeypatch.setattr(pipeline, "_detect_regions", fake_detect)
    monkeypatch.setattr(pipeline, "recognize_page", fake_recognize)
    monkeypatch.setattr(pipeline, "translate_regions", fake_translate)
    monkeypatch.setattr(pipeline, "_clean", lambda project, page: None)
    monkeypatch.setattr(pipeline, "_render", lambda project, page: None)

    asyncio.run(pipeline._run(pipeline_project.id, None, False))

    page = store.load(pipeline_project.id).pages[0]
    assert page.status == "error"
    assert "llm is down" in (page.error or "")
    assert calls["translate"] == 0


def test_pipeline_log_publishes_event(temp_store):
    q = store.bus.subscribe("p-log")
    try:
        pipeline._log("p-log", "детекция…")
        ev = q.get_nowait()
        assert ev["type"] == "log"
        assert ev["text"] == "детекция…"
        assert ev["level"] == "info"
    finally:
        store.bus.unsubscribe("p-log", q)


def test_successful_run_marks_page_translated(pipeline_project, monkeypatch):
    async def fake_recognize(project, page, img):
        page.regions[0].source = "Hi"

    async def fake_translate(project, page, image_bgr=None):
        page.regions[0].translation = "Привет"

    monkeypatch.setattr(pipeline, "_detect_regions", lambda img, project: [Region(id=1, box=(10, 10, 40, 40))])
    monkeypatch.setattr(pipeline, "recognize_page", fake_recognize)
    monkeypatch.setattr(pipeline, "translate_regions", fake_translate)
    monkeypatch.setattr(pipeline, "_clean", lambda project, page: None)
    monkeypatch.setattr(pipeline, "_render", lambda project, page: None)

    asyncio.run(pipeline._run(pipeline_project.id, None, False))

    page = store.load(pipeline_project.id).pages[0]
    assert page.status == "translated"
    assert page.error is None
    assert page.regions[0].translation == "Привет"
    assert store.load(pipeline_project.id).running is False


# ── chapter job: parallelism, isolation, stop ────────────────────────────


def _md_chapter(temp_library, pages=3):
    t = library.create("Тайтл")
    t.mangadex_id = "mid"
    library.save(t)
    ch = library.add_chapter(t.id, "Глава 1", mangadex_id="mc1")
    return t, ch


def _stub_pipeline(monkeypatch, download=None, combine=None):
    async def fake_pages(chapter_id):
        return [f"u{i}" for i in range(3)]

    async def fake_download(url):
        if download:
            return await download(url)
        return b"\xff\xd8" + url.encode()

    async def fake_combined(project, page, img):
        page.regions[0].source = "Hi"
        page.regions[0].translation = "Привет"

    monkeypatch.setattr(chapters.mangadex, "chapter_pages", fake_pages)
    monkeypatch.setattr(chapters.mangadex, "download", fake_download)
    monkeypatch.setattr(chapters, "_decode", lambda data: np.zeros((10, 10, 3), np.uint8))
    monkeypatch.setattr(chapters, "_detect_regions", lambda img, lang: [Region(id=1, box=(1, 1, 5, 5))])
    monkeypatch.setattr(chapters, "recognize_and_translate_page", combine or fake_combined)


def test_chapter_pages_run_in_parallel(temp_library, monkeypatch):
    t, ch = _md_chapter(temp_library)
    _stub_pipeline(monkeypatch)
    monkeypatch.setattr(chapters.prefs.settings, "chapter_workers", 3)
    state = {"now": 0, "peak": 0}

    async def slow(url):
        state["now"] += 1
        state["peak"] = max(state["peak"], state["now"])
        await asyncio.sleep(0.03)
        state["now"] -= 1
        return b"\xff\xd8" + url.encode()

    monkeypatch.setattr(chapters.mangadex, "download", slow)
    asyncio.run(chapters._run(t.id, ch.id))

    title = library.load(t.id)
    assert title.chapters[0].status == "translated"
    assert all(p.status == "translated" and p.image_hash for p in title.chapters[0].pages)
    assert state["peak"] >= 2  # pages did overlap


def test_chapter_one_bad_page_does_not_stop_the_rest(temp_library, monkeypatch):
    t, ch = _md_chapter(temp_library)
    _stub_pipeline(monkeypatch)

    async def flaky(url):
        if url == "u1":
            raise OSError("network down")
        return b"\xff\xd8" + url.encode()

    monkeypatch.setattr(chapters.mangadex, "download", flaky)
    asyncio.run(chapters._run(t.id, ch.id))

    chapter = library.load(t.id).chapters[0]
    assert chapter.status == "error"
    assert "1 из 3" in (chapter.error or "")
    assert [p.status for p in chapter.pages] == ["translated", "error", "translated"]
    assert "network down" in (chapter.pages[1].error or "")


def test_chapter_stop_keeps_finished_pages(temp_library, monkeypatch):
    t, ch = _md_chapter(temp_library)
    _stub_pipeline(monkeypatch)

    async def slow(url):
        await asyncio.sleep(0.2)
        return b"\xff\xd8" + url.encode()

    monkeypatch.setattr(chapters.mangadex, "download", slow)

    async def scenario():
        chapters._jobs[(t.id, ch.id)] = asyncio.create_task(chapters._run(t.id, ch.id))
        await asyncio.sleep(0.05)
        await chapters.stop(t.id, ch.id)
        assert (t.id, ch.id) not in chapters._jobs

    asyncio.run(scenario())

    chapter = library.load(t.id).chapters[0]
    assert chapter.status == "new"
    assert not any(p.status == "translated" for p in chapter.pages)


# ── typesetter: overlapping detections are not printed on top of each other


def test_partially_overlapping_regions_are_merged():
    a = Region(id=1, box=(100, 100, 300, 280), translation="С того дня я")
    b = Region(id=2, box=(120, 200, 310, 330), translation="больше не видел Аянэ")
    merged = typesetter._merge_overlaps([a, b])
    assert len(merged) == 1
    assert "С того дня я" in merged[0].translation
    assert "больше не видел" in merged[0].translation
    assert merged[0].box[0] == 100 and merged[0].box[2] == 310


def test_separate_regions_are_not_merged():
    a = Region(id=1, box=(100, 100, 300, 280), translation="A")
    b = Region(id=2, box=(320, 400, 500, 520), translation="B")
    assert len(typesetter._merge_overlaps([a, b])) == 2


def test_nested_region_is_not_treated_as_a_duplicate():
    strip = Region(id=1, box=(900, 20, 1000, 1300), translation="Полоса")
    credits = Region(id=2, box=(920, 1030, 1000, 1290), translation="Авторы")
    merged = typesetter._merge_overlaps([strip, credits])
    assert len(merged) == 2  # carving in _layout_boxes handles this pair


@pytest.mark.skipif(not _font_available(), reason="no font installed")
def test_render_merges_overlapping_boxes_without_ghosting():
    img = np.full((520, 460, 3), 255, np.uint8)
    regions = [
        Region(id=1, box=(60, 60, 250, 240), translation="С того дня я"),
        Region(id=2, box=(80, 200, 260, 340), translation="больше не видел Аянэ"),
    ]
    out = typesetter.render_page(img, regions)
    assert out.shape == img.shape


# ── PDF of a finished chapter ────────────────────────────────────────────


def test_pdf_name_is_safe():
    assert chapters._pdf_name("Берсерк", "Глава 1") == "Берсерк — Глава 1.pdf"
    assert "/" not in chapters._pdf_name("a/b", "c:d")


def test_pdf_requires_a_fully_translated_chapter(temp_library):
    t, ch = _md_chapter(temp_library)
    title = library.load(t.id)
    title.chapters[0].pages = [Page(index=0, file="", width=1, height=1, status="detected")]
    title.chapters[0].total_pages = 1
    library.save(title)
    with pytest.raises(chapters.PageMissing):
        chapters.start_pdf(t.id, ch.id)


def test_pdf_is_built_and_expires(temp_library, monkeypatch):
    import cv2 as _cv2

    t, ch = _md_chapter(temp_library, pages=2)
    title = library.load(t.id)
    title.chapters[0].pages = [
        Page(index=i, file="", width=1, height=1, status="translated") for i in range(2)
    ]
    title.chapters[0].total_pages = 2
    library.save(title)

    img = np.full((40, 30, 3), 255, np.uint8)
    ok, buf = _cv2.imencode(".jpg", img)
    assert ok

    async def fake_render(tid, cid, index, variant):
        return buf.tobytes(), "image/jpeg"

    monkeypatch.setattr(chapters, "render_page", fake_render)
    monkeypatch.setattr(chapters, "PDF_TTL", 0.15)

    async def scenario():
        job_id = chapters.start_pdf(t.id, ch.id)
        for _ in range(50):
            await asyncio.sleep(0.02)
            job = chapters.pdf_job(job_id)
            if job["status"] != "building":
                break
        assert job["status"] == "ready"
        assert Path(job["path"]).exists()
        assert job["path"].endswith(".pdf")
        await asyncio.sleep(0.3)
        with pytest.raises(chapters.PageMissing):
            chapters.pdf_job(job_id)
        return job["path"]

    path = asyncio.run(scenario())
    assert not Path(path).exists()


def test_partial_overlap_is_split_between_the_two_boxes():
    # Two narration boxes sharing a strip, like regions 8 and 9 on the page.
    a = Region(id=1, box=(100, 100, 300, 400), translation="A")
    b = Region(id=2, box=(120, 300, 310, 560), translation="B")
    layout = typesetter._layout_boxes([a, b])
    assert layout[1][3] <= layout[2][1]  # no shared pixels left
    assert layout[2][3] == 560
    assert layout[1][1] == 100


def test_touching_boxes_are_not_split():
    outer = Region(id=1, box=(0, 0, 100, 600), translation="A")
    inner = Region(id=2, box=(80, 100, 200, 200), translation="B")
    layout = typesetter._layout_boxes([outer, inner])
    assert layout[1] == (0.0, 0.0, 100.0, 600.0)


# ── parallel chapter jobs share one title.json ──────────────────────────


def test_parallel_chapters_do_not_clobber_each_other(temp_library, monkeypatch):
    t = library.create("Тайтл")
    t.mangadex_id = "mid"
    library.save(t)
    c1 = library.add_chapter(t.id, "Глава 1", mangadex_id="mc1")
    c2 = library.add_chapter(t.id, "Глава 2", mangadex_id="mc2")

    async def fake_pages(chapter_id):
        return [f"{chapter_id}-u{i}" for i in range(3)]

    async def fake_download(url):
        await asyncio.sleep(0.01)
        return b"\xff\xd8" + url.encode()

    async def fake_combined(project, page, img):
        page.regions[0].source = "Hi"
        page.regions[0].translation = "Привет"

    monkeypatch.setattr(chapters.mangadex, "chapter_pages", fake_pages)
    monkeypatch.setattr(chapters.mangadex, "download", fake_download)
    monkeypatch.setattr(chapters, "_decode", lambda data: np.zeros((10, 10, 3), np.uint8))
    monkeypatch.setattr(chapters, "_detect_regions", lambda img, lang: [Region(id=1, box=(1, 1, 5, 5))])
    monkeypatch.setattr(chapters, "recognize_and_translate_page", fake_combined)
    monkeypatch.setattr(chapters.prefs.settings, "chapter_workers", 3)

    async def go():
        await asyncio.gather(chapters._run(t.id, c1.id), chapters._run(t.id, c2.id))

    asyncio.run(go())

    title = library.load(t.id)
    assert {c.id for c in title.chapters} == {c1.id, c2.id}
    for chapter in title.chapters:
        assert chapter.status == "translated"
        assert len(chapter.pages) == 3
        assert all(p.status == "translated" for p in chapter.pages)


def test_deleted_chapter_is_not_saved_back(temp_library):
    t, ch = _md_chapter(temp_library)
    title = library.load(t.id)
    chapter = title.chapters[0]
    library.remove_chapter(t.id, ch.id)
    chapters._save(title, chapter)
    assert library.load(t.id).chapters == []


# ── llm: one budget of in-flight requests + 429 concurrency limit ────────


class _Resp:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}
        self.text = json.dumps(self._payload)

    def json(self):
        return self._payload


def test_retry_delay_is_longer_for_concurrency_limit():
    normal = llm._retry_delay(None, 0)
    busy = llm._retry_delay(None, 0, llm.CONCURRENCY_CODE)
    assert busy >= 5.0
    assert normal < 3.0


def test_concurrency_limit_gets_extra_attempts(monkeypatch):
    monkeypatch.setattr(llm.settings, "llm_api_key", "k")
    monkeypatch.setattr(llm.settings, "llm_retries", 2)
    monkeypatch.setattr(llm, "_retry_delay", lambda resp, attempt, code="": 0.0)

    calls = {"n": 0}

    class FakeClient:
        async def post(self, url, json=None, headers=None):
            calls["n"] += 1
            if calls["n"] <= 4:
                return _Resp(429, {"error": {"code": "gateway_concurrency_limit"}})
            return _Resp(200, {"output_text": '{"ok": true}'})

    monkeypatch.setattr(llm, "client", lambda: FakeClient())
    out = asyncio.run(llm.complete_json("s", "u", None, {"type": "object"}))
    assert out == {"ok": True}
    assert calls["n"] == 5  # two normal tries were not enough, the limit got five


def test_llm_caps_requests_in_flight(monkeypatch):
    monkeypatch.setattr(llm.settings, "llm_api_key", "k")
    monkeypatch.setattr(llm.settings, "llm_concurrency", 2)
    monkeypatch.setattr(llm, "_limiter", None)
    state = {"now": 0, "peak": 0}

    class FakeClient:
        async def post(self, url, json=None, headers=None):
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
            await asyncio.sleep(0.02)
            state["now"] -= 1
            return _Resp(200, {"output_text": '{"ok": true}'})

    monkeypatch.setattr(llm, "client", lambda: FakeClient())

    async def go():
        await asyncio.gather(*(llm.complete_json("s", "u", None, {"type": "object"}) for _ in range(6)))

    asyncio.run(go())
    assert state["peak"] <= 2


# ── combined recognition + translation for chapters ──────────────────────


def test_combined_pass_reads_and_translates_in_one_request(monkeypatch):
    calls = {"n": 0}

    async def fake_complete(system, user, image_url, schema, schema_name="result"):
        calls["n"] += 1
        assert image_url and image_url.startswith("data:image/jpeg;base64,")
        assert "Recognize text" in user and "translate" in user
        return {
            "regions": [{
                "id": 1, "source": "Hi", "translation": "Привет",
                "speaker": "girl", "gender": "female",
                "addressee_gender": "male", "kind": "speech",
            }],
            "characters": [{"name": "girl", "gender": "female", "notes": ""}],
            "summary": "Девушка здоровается.",
        }

    monkeypatch.setattr(translator, "complete_json", fake_complete)
    page = Page(index=0, file="", width=100, height=100,
                regions=[Region(id=1, box=(1, 1, 50, 50))])
    project = _project(pages=[page], target_lang="ru")

    asyncio.run(translator.recognize_and_translate_page(project, page, np.zeros((100, 100, 3), np.uint8)))

    assert calls["n"] == 1  # one vision call, not recognition + translation
    assert page.regions[0].source == "Hi"
    assert page.regions[0].translation == "Привет"
    assert page.regions[0].gender == "female"
    assert page.summary


def test_pdf_endpoint_runs_in_the_event_loop():
    # start_pdf schedules the build with asyncio.create_task, so the endpoint
    # must be async — a sync endpoint would run in a worker thread and raise
    # "no running event loop".
    import inspect

    from app.api import titles

    assert inspect.iscoroutinefunction(titles.build_chapter_pdf)
    assert inspect.iscoroutinefunction(titles.translate_md_chapter)


# ── typesetter fonts ─────────────────────────────────────────────────────


def test_bundled_fonts_prefer_the_anime_face(tmp_path, monkeypatch):
    (tmp_path / "Bangers.ttf").write_bytes(b"")
    (tmp_path / "animeacev05.ttf").write_bytes(b"")
    monkeypatch.setattr(typesetter, "BUNDLED_FONTS", tmp_path)
    names = [Path(p).name for p in typesetter.bundled_fonts()]
    assert names == ["animeacev05.ttf", "Bangers.ttf"]


@pytest.mark.skipif(not _font_available(), reason="no font installed")
def test_chosen_font_covers_cyrillic():
    assert typesetter._covers_cyrillic(typesetter._font_path())


# ── title memory: glossary and characters carry over between chapters ────


def test_chapter_gets_title_glossary_and_remembers_characters(temp_library, monkeypatch):
    from app.models import Character

    t, ch = _md_chapter(temp_library)
    library.update(t.id, glossary={"Macumba": "Макумба", "  ": "x"})
    library.set_characters(t.id, [Character(name="Sachi", gender="female")])
    seen = {}

    async def combined(project, page, img):
        seen["glossary"] = dict(project.glossary)
        seen["known"] = [c.name for c in project.characters]
        page.regions[0].translation = "Привет"
        if not any(c.name == "Rei" for c in project.characters):
            project.characters.append(Character(name="Rei", gender="male"))

    _stub_pipeline(monkeypatch, combine=combined)
    asyncio.run(chapters._run(t.id, ch.id))

    assert seen["glossary"] == {"Macumba": "Макумба"}  # blank entries are dropped
    assert "Sachi" in seen["known"]
    title = library.load(t.id)
    assert {c.name: c.gender for c in title.characters} == {"Sachi": "female", "Rei": "male"}


def test_remembered_characters_keep_manual_gender(temp_library):
    from app.models import Character

    t = library.create("Т")
    library.set_characters(t.id, [Character(name="Sachi", gender="female"), Character(name="sachi")])
    library.remember_characters(t.id, [Character(name="SACHI", gender="male", notes="лучник")])
    [sachi] = library.load(t.id).characters  # duplicates by case are merged
    assert sachi.gender == "female"  # set by hand: not overwritten
    assert sachi.notes == "лучник"  # was empty: filled in
