"""HTTP-level tests through FastAPI's TestClient.

The client is created without entering the lifespan, so the ONNX detector is
never loaded; data lives in a temporary directory; no network is touched.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import library, llm, store
from app.api import projects
from app.config import settings
from app.main import app
from app.models import Chapter, Region


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path / "projects")
    monkeypatch.setattr(library, "ROOT", tmp_path / "titles")
    store._cache.clear()
    store._save_locks.clear()
    projects._previews._items.clear()
    yield TestClient(app)
    store._cache.clear()
    store._save_locks.clear()


def _png(w=40, h=30) -> bytes:
    ok, buf = cv2.imencode(".png", np.full((h, w, 3), 255, np.uint8))
    assert ok
    return buf.tobytes()


def _upload(client, names=("page10.png", "page2.png")):
    files = [("files", (n, _png(), "image/png")) for n in names]
    resp = client.post("/api/projects", files=files, data={"title": "Тест"})
    assert resp.status_code == 200, resp.text
    return resp.json()


# ── basics ───────────────────────────────────────────────────────────────


def test_health_reports_llm_settings(client):
    body = client.get("/api/health").json()
    assert body["ok"] is True
    assert body["llm_api"] in ("responses", "chat")


def test_no_cors_for_foreign_origins(client):
    resp = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in resp.headers


def test_spa_is_served(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    assert client.get("/app.js").headers["cache-control"] == "no-store"


# ── projects ─────────────────────────────────────────────────────────────


def test_create_project_sorts_pages_naturally(client):
    project = _upload(client)
    assert project["title"] == "Тест"
    assert [p["file"] for p in project["pages"]] == ["0000.png", "0001.png"]
    assert [p["width"] for p in project["pages"]] == [40, 40]
    listed = client.get("/api/projects").json()
    assert [p["id"] for p in listed] == [project["id"]]


def test_create_project_rejects_non_images(client):
    resp = client.post("/api/projects", files=[("files", ("notes.txt", b"hi", "text/plain"))])
    assert resp.status_code == 400


def test_create_project_cleans_up_when_nothing_decodes(client):
    resp = client.post("/api/projects", files=[("files", ("broken.png", b"not a png", "image/png"))])
    assert resp.status_code == 400
    assert client.get("/api/projects").json() == []


def test_unknown_and_malicious_ids_are_404(client):
    assert client.get("/api/projects/nope").status_code == 404
    assert client.get("/api/titles/nope").status_code == 404


def test_patch_and_delete_project(client):
    pid = _upload(client)["id"]
    resp = client.patch(f"/api/projects/{pid}", json={"title": "Новое", "glossary": {"Hero": "Герой"}})
    assert resp.json()["title"] == "Новое"
    assert client.get(f"/api/projects/{pid}").json()["glossary"] == {"Hero": "Герой"}
    assert client.delete(f"/api/projects/{pid}").json() == {"ok": True}
    assert client.get(f"/api/projects/{pid}").status_code == 404


def test_page_variants_fall_back_to_original(client):
    pid = _upload(client)["id"]
    for variant in ("original", "clean", "translated"):
        resp = client.get(f"/api/projects/{pid}/pages/0/{variant}")
        assert resp.status_code == 200, variant
        assert resp.headers["content-type"] == "image/png"
    assert client.get(f"/api/projects/{pid}/pages/0/bogus").status_code == 404
    assert client.get(f"/api/projects/{pid}/pages/9/original").status_code == 404


def _add_region(pid: str) -> None:
    p = store.load(pid)
    p.pages[0].regions.append(Region(id=1, box=(2, 2, 20, 20), source="Hi", translation="Привет"))
    store.save(p)


def test_preview_is_cached_until_the_page_changes(client, monkeypatch):
    pid = _upload(client)["id"]
    _add_region(pid)
    calls = []
    real = projects.annotate
    monkeypatch.setattr(projects, "annotate", lambda *a, **k: calls.append(1) or real(*a, **k))

    url = f"/api/projects/{pid}/pages/0/annotated"
    assert client.get(url).headers["content-type"] == "image/jpeg"
    client.get(url)
    assert len(calls) == 1  # second request served from cache

    resp = client.patch(f"/api/projects/{pid}/pages/0/regions/1", json={"translation": "Здравствуй"})
    assert resp.json()["translation"] == "Здравствуй"
    client.get(url)
    assert len(calls) == 2  # edit invalidated the preview


def test_patch_unknown_region_is_404(client):
    pid = _upload(client)["id"]
    assert client.patch(f"/api/projects/{pid}/pages/0/regions/42", json={}).status_code == 404


def test_preview_cache_evicts_oldest():
    cache = projects.PreviewCache(max_items=2)
    for i in range(3):
        cache.put(("p", i, "detected", ""), b"x")
    assert cache.get(("p", 0, "detected", "")) is None
    assert cache.get(("p", 2, "detected", "")) == b"x"


# ── titles ───────────────────────────────────────────────────────────────


def test_title_crud(client):
    resp = client.post("/api/titles", data={"name": "Тайтл", "author": "Автор"},
                       files={"cover": ("c.png", _png(), "image/png")})
    assert resp.status_code == 200, resp.text
    tid = resp.json()["id"]
    assert client.get(f"/api/titles/{tid}/cover").status_code == 200
    assert client.patch(f"/api/titles/{tid}", json={"name": "Другое"}).json()["name"] == "Другое"
    assert client.patch("/api/titles/nope", json={"name": "x"}).status_code == 404

    chapter = client.post(f"/api/titles/{tid}/chapters", json={"name": "Глава 1"}).json()
    assert client.delete(f"/api/titles/{tid}/chapters/{chapter['id']}").status_code == 200
    assert client.delete(f"/api/titles/{tid}/chapters/{chapter['id']}").status_code == 404

    assert client.delete(f"/api/titles/{tid}").status_code == 200
    assert client.get(f"/api/titles/{tid}").status_code == 404


def test_title_without_name_is_400(client):
    assert client.post("/api/titles", data={"name": "   "}).status_code == 400


def test_import_with_bad_link_is_400(client):
    resp = client.post("/api/titles/import", json={"url": "https://example.com/not-mangadex"})
    assert resp.status_code == 400


def test_local_title_has_no_remote_chapters(client):
    tid = client.post("/api/titles", data={"name": "Локальный"}).json()["id"]
    assert client.get(f"/api/titles/{tid}/md-chapters").json()["chapters"] == []


def test_unknown_chapter_is_404(client):
    tid = client.post("/api/titles", data={"name": "Т"}).json()["id"]
    assert client.get(f"/api/titles/{tid}/chapters/nope").status_code == 404
    assert client.get(f"/api/titles/{tid}/chapters/nope/pages/0/translated").status_code == 404
    assert client.post(f"/api/titles/{tid}/chapters/nope/pdf").status_code == 404


def test_pdf_of_unfinished_chapter_is_409(client):
    tid = client.post("/api/titles", data={"name": "Т"}).json()["id"]
    title = library.load(tid)
    title.chapters.append(Chapter(id="c1", name="Глава", created_at=1.0, mangadex_id="m1", total_pages=3))
    library.save(title)
    assert client.post(f"/api/titles/{tid}/chapters/c1/pdf").status_code == 409


def test_unknown_pdf_job_is_404(client):
    tid = client.post("/api/titles", data={"name": "Т"}).json()["id"]
    assert client.get(f"/api/titles/{tid}/chapters/c1/pdf/nope").status_code == 404
    assert client.get(f"/api/titles/{tid}/chapters/c1/pdf/nope/file").status_code == 404


# ── LLM wire formats ─────────────────────────────────────────────────────


def test_build_request_responses_api(monkeypatch):
    monkeypatch.setattr(settings, "llm_api", "responses")
    url, body = llm._build_request("sys", "hi", "data:x", {"type": "object"}, "r")
    assert url.endswith("/responses")
    assert body["instructions"] == "sys"
    assert body["input"][0]["content"][1] == {"type": "input_image", "image_url": "data:x"}
    assert body["text"]["format"]["name"] == "r"


def test_build_request_chat_completions(monkeypatch):
    monkeypatch.setattr(settings, "llm_api", "chat")
    monkeypatch.setattr(settings, "llm_base_url", "http://localhost:11434/v1/")
    url, body = llm._build_request("sys", "hi", "data:x", {"type": "object"}, "r")
    assert url == "http://localhost:11434/v1/chat/completions"
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert body["messages"][1]["content"][1] == {"type": "image_url", "image_url": {"url": "data:x"}}
    assert body["response_format"]["json_schema"]["name"] == "r"

    llm._drop_structured_output(body, "sys + schema")
    assert "response_format" not in body
    assert body["messages"][0]["content"] == "sys + schema"


def test_output_text_reads_chat_completions():
    data = {"choices": [{"message": {"content": '{"a": 1}'}}]}
    assert llm._parse_json(llm._output_text(data)) == {"a": 1}


def test_legacy_codex_env_names_still_work(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("CODEX_API_KEY", "old-key")
    monkeypatch.setenv("CODEX_MODEL", "old-model")
    s = Settings(_env_file=None)
    assert s.llm_api_key == "old-key"
    assert s.llm_model == "old-model"

    monkeypatch.setenv("LLM_API_KEY", "new-key")
    assert Settings(_env_file=None).llm_api_key == "new-key"


# ── settings ─────────────────────────────────────────────────────────────


@pytest.fixture()
def temp_prefs():
    from app import prefs

    return prefs  # conftest already points it at a temporary settings.json


def test_settings_roundtrip(client, temp_prefs):
    state = client.get("/api/settings").json()
    assert state["prefs"]["target_lang"] == "ru"
    assert any(m["id"] == "gpt-6.2-sol" for m in state["models"])
    assert "uk" in state["target_langs"]

    state = client.put("/api/settings", json={"model": "gpt-6.1-terra", "target_lang": "en", "ui_lang": "en"}).json()
    assert state["prefs"] == {"model": "gpt-6.1-terra", "target_lang": "en", "ui_lang": "en", "chapter_workers": 0}
    assert state["effective"]["model"] == "gpt-6.1-terra"

    temp_prefs.reset_cache()  # survives a restart: read back from disk
    assert temp_prefs.model() == "gpt-6.1-terra"
    assert client.get("/api/health").json()["model"] == "gpt-6.1-terra"


def test_settings_reject_bad_values(client, temp_prefs):
    assert client.put("/api/settings", json={"target_lang": "xx"}).status_code == 400
    assert client.put("/api/settings", json={"model": "gpt-5.5"}).status_code == 400  # retired, not listed
    assert client.put("/api/settings", json={"model": "no-such-model"}).status_code == 400
    assert client.put("/api/settings", json={"chapter_workers": 99}).status_code == 400
    assert client.put("/api/settings", json={"ui_lang": "de"}).status_code == 422


def test_selected_model_goes_into_llm_requests(temp_prefs):
    temp_prefs.update(model="gpt-6-sol")
    _, body = llm._build_request("s", "u", None, {}, "r")
    assert body["model"] == "gpt-6-sol"
    _, body = llm._build_request("s", "u", None, {}, "r", model="gpt-6.2-sol")
    assert body["model"] == "gpt-6.2-sol"  # an explicit model (the check) wins


def test_new_project_uses_target_language_from_settings(client, temp_prefs):
    temp_prefs.update(target_lang="uk")
    assert _upload(client)["target_lang"] == "uk"


def test_check_model_reports_vision(client, temp_prefs, monkeypatch):
    seen = {}

    async def reads(system, user, image, schema, name, model=None):
        seen["model"], seen["image"] = model, image
        return {"text": "MANGA\nTRANSLATE 42"}

    monkeypatch.setattr(llm, "complete_json", reads)
    body = client.post("/api/settings/check-model", json={"model": "gpt-6-luna"}).json()
    assert body["ok"] is True
    assert seen["model"] == "gpt-6-luna"
    assert seen["image"].startswith("data:image/jpeg;base64,")

    async def blind(*a, **k):
        return {"text": "I cannot see images"}

    monkeypatch.setattr(llm, "complete_json", blind)
    assert client.post("/api/settings/check-model", json={"model": "x"}).json()["ok"] is False

    async def fails(*a, **k):
        raise llm.LLMError("LLM 404: retired")

    monkeypatch.setattr(llm, "complete_json", fails)
    body = client.post("/api/settings/check-model", json={"model": "gpt-5.5"}).json()
    assert body["ok"] is False and "retired" in body["error"]


# ── MangaDex languages ───────────────────────────────────────────────────


def test_md_chapters_lists_languages_and_remembers_choice(client, monkeypatch):
    from app import chapters

    feed = [
        {"id": "a1", "number": "1", "language": "en", "pages": 10, "external": False, "group": "TL"},
        {"id": "a2", "number": "2", "language": "en", "pages": 10, "external": False, "group": "TL"},
        {"id": "b1", "number": "1", "language": "es-la", "pages": 9, "external": False, "group": "LatAm"},
        {"id": "c1", "number": "1", "language": "ja", "pages": 0, "external": True, "group": ""},
    ]

    async def fake_list(manga_id, lang=None, include_external=False):
        assert lang == ""  # every language at once
        return [c for c in feed if c["external"] == include_external]

    monkeypatch.setattr(chapters.mangadex, "chapter_list", fake_list)
    chapters._feed_cache.clear()
    tid = client.post("/api/titles", data={"name": "MD"}).json()["id"]
    title = library.load(tid)
    title.mangadex_id = "m"
    title.source_lang = "fr"  # not on MangaDex for this title: falls back to English
    library.save(title)

    body = client.get(f"/api/titles/{tid}/md-chapters").json()
    assert body["language"] == "en"
    assert [lang["code"] for lang in body["languages"]] == ["en", "es-la", "ja"]
    assert body["languages"][2] == {"code": "ja", "chapters": 0, "external": 1}
    assert [c["id"] for c in body["chapters"]] == ["a1", "a2"]

    body = client.get(f"/api/titles/{tid}/md-chapters?lang=es-la").json()
    assert [c["group"] for c in body["chapters"]] == ["LatAm"]
    assert library.load(tid).source_lang == "es-la"  # remembered for next time
    assert client.get(f"/api/titles/{tid}/md-chapters").json()["language"] == "es-la"


def test_title_glossary_and_characters_api(client):
    tid = client.post("/api/titles", data={"name": "Т"}).json()["id"]
    body = client.patch(f"/api/titles/{tid}", json={"glossary": {"Guild": "Гильдия"}}).json()
    assert body["glossary"] == {"Guild": "Гильдия"}
    body = client.put(f"/api/titles/{tid}/characters", json=[{"name": "Rei", "gender": "male"}]).json()
    assert body["characters"] == [{"name": "Rei", "gender": "male", "notes": ""}]
    assert client.put(f"/api/titles/{tid}/characters", json=[{"name": "X", "gender": "robot"}]).status_code == 422


# ── usage ────────────────────────────────────────────────────────────────


def test_usage_is_recorded_per_scope_and_summarised(client):
    from app import usage

    token = usage.scope.set("chapter:T:c1")
    try:
        usage.record("gpt-6.2-sol", {"input_tokens": 1000, "output_tokens": 200,
                                     "input_tokens_details": {"cached_tokens": 800}})
        usage.record("gpt-6.1-terra", {"prompt_tokens": 100, "completion_tokens": 50})  # chat format
    finally:
        usage.scope.reset(token)
    usage.record("gpt-6.2-sol", None)  # no usage in the answer: nothing stored

    spent = usage.by_scope("chapter:T:")["chapter:T:c1"]
    assert spent["tokens"] == 1350 and spent["cached"] == 800 and spent["requests"] == 2
    assert spent["cost"] == 1200 * 4 + 150 * 1.5
    body = client.get("/api/settings/usage").json()
    assert body["today"]["tokens"] == body["total"]["tokens"] == 1350
    assert [m["model"] for m in body["models"]] == ["gpt-6.2-sol", "gpt-6.1-terra"]
    assert usage.estimate(10, "gpt-6.2-sol") == {"model": "gpt-6.2-sol", "tokens": 12000, "cost": 48000.0}
    assert usage.estimate(10, "gpt-6-luna") is None  # no history for this model yet


def test_llm_call_records_usage(monkeypatch):
    import asyncio

    import httpx

    from app import usage

    monkeypatch.setattr(settings, "llm_api_key", "k")
    answer = {"output_text": '{"a": 1}', "usage": {"input_tokens": 10, "output_tokens": 5}}

    class FakeClient:
        is_closed = False

        async def post(self, url, json, headers):
            return httpx.Response(200, json=answer)

    monkeypatch.setattr(llm, "_client", FakeClient())
    token = usage.scope.set("project:p1")
    try:
        assert asyncio.run(llm.complete_json("s", "u", None, {}, "r")) == {"a": 1}
    finally:
        usage.scope.reset(token)
        llm._client = None
    assert usage.by_scope("project:")["project:p1"]["tokens"] == 15


# ── editing translations ─────────────────────────────────────────────────


def test_lab_edit_redraws_the_finished_page(client, monkeypatch):
    pid = _upload(client)["id"]
    _add_region(pid)
    drawn = []
    real = projects.typesetter.render_page
    def spy(img, regions, lang="ru"):
        drawn.append([r.translation for r in regions])
        return real(img, regions, lang)

    monkeypatch.setattr(projects.typesetter, "render_page", spy)

    client.patch(f"/api/projects/{pid}/pages/0/regions/1", json={"translation": "Сначала"})
    assert drawn == []  # not typeset yet: nothing to redraw

    store.write_png(store.final_path(pid, 0), np.full((30, 40, 3), 255, np.uint8))
    client.patch(f"/api/projects/{pid}/pages/0/regions/1", json={"translation": "Потом"})
    assert drawn == [["Потом"]]
    body = client.get(f"/api/projects/{pid}/pages/0/regions").json()
    assert body["width"] == 40 and body["regions"][0]["translation"] == "Потом"


def _chapter_with_region(client, status="translated"):
    from app.models import Page

    tid = client.post("/api/titles", data={"name": "Т"}).json()["id"]
    title = library.load(tid)
    page = Page(index=0, file="", width=100, height=200, status="translated",
                regions=[Region(id=1, box=(1, 1, 50, 50), source="Hi", translation="Привет")])
    title.chapters.append(Chapter(id="c1", name="Глава", created_at=1.0, mangadex_id="m1",
                                  total_pages=1, status=status, pages=[page]))
    library.save(title)
    return tid


def test_chapter_region_edit(client):
    tid = _chapter_with_region(client)
    body = client.get(f"/api/titles/{tid}/chapters/c1/pages/0/regions").json()
    assert body["height"] == 200 and body["regions"][0]["source"] == "Hi"

    resp = client.patch(f"/api/titles/{tid}/chapters/c1/pages/0/regions/1", json={"translation": " Здравствуй "})
    assert resp.json()["translation"] == "Здравствуй"
    assert library.load(tid).chapters[0].pages[0].regions[0].translation == "Здравствуй"

    missing = client.patch(f"/api/titles/{tid}/chapters/c1/pages/0/regions/9", json={"translation": "x"})
    assert missing.status_code == 404
    assert client.get(f"/api/titles/{tid}/chapters/c1/pages/5/regions").status_code == 404
    assert client.get(f"/api/titles/{tid}/chapters/zz/pages/0/regions").status_code == 404


def test_chapter_region_edit_refused_while_translating(client):
    tid = _chapter_with_region(client, status="translating")
    resp = client.patch(f"/api/titles/{tid}/chapters/c1/pages/0/regions/1", json={"translation": "x"})
    assert resp.status_code == 409


# ── Bubble geometry, hand-made bubbles, fonts, uploaded chapters ─────────

def test_chapter_region_geometry(client):
    tid = _chapter_with_region(client)
    base = f"/api/titles/{tid}/chapters/c1/pages/0/regions/1"

    body = client.patch(base, json={"box": [5, 6, 60, 70], "rotation": 90}).json()
    assert body["box"] == [5, 6, 60, 70] and body["rotation"] == 90
    assert body["translation"] == "Привет"  # untouched fields survive

    body = client.patch(base, json={"bubble": [0, 0, 80, 90], "rotation": 360}).json()
    assert body["bubble"] == [0, 0, 80, 90] and body["rotation"] == 0  # 360 == upright

    body = client.patch(base, json={"rotation": -45}).json()
    assert body["rotation"] == 315

    assert client.patch(base, json={"bubble": []}).json()["bubble"] is None
    assert client.patch(base, json={"box": [10, 10, 12, 12]}).status_code == 404  # too small

    page = library.load(tid).chapters[0].pages[0]
    assert page.regions[0].box == (5, 6, 60, 70)  # rejected edit changed nothing further


def test_chapter_region_add_and_delete(client):
    tid = _chapter_with_region(client)
    base = f"/api/titles/{tid}/chapters/c1/pages/0/regions"

    added = client.post(base, json={"box": [5, 5, 40, 40], "translation": "Новый"}).json()
    assert added["id"] == 2 and added["translation"] == "Новый"
    assert len(library.load(tid).chapters[0].pages[0].regions) == 2

    assert client.delete(f"{base}/2").json() == {"ok": True}
    assert len(library.load(tid).chapters[0].pages[0].regions) == 1
    assert client.delete(f"{base}/99").json() == {"ok": False}


def test_fonts_list_and_pick(client):
    fonts = client.get("/api/titles/fonts").json()
    assert fonts and {"id", "name"} <= set(fonts[0])
    picked = fonts[-1]["id"]

    tid = client.post("/api/titles", data={"name": "Т"}).json()["id"]
    assert client.patch(f"/api/titles/{tid}", json={"font": picked}).json()["font"] == picked
    assert client.patch(f"/api/titles/{tid}", json={"font": "nope.ttf"}).status_code == 400
    assert client.patch(f"/api/titles/{tid}", json={"font": ""}).json()["font"] == ""


def test_uploaded_chapter_stores_base64_and_renders(client):
    tid = client.post("/api/titles", data={"name": "Т"}).json()["id"]
    files = [("files", ("p2.png", _png(), "image/png")), ("files", ("p1.png", _png(50, 40), "image/png"))]
    chapter = client.post(f"/api/titles/{tid}/chapters/upload",
                          data={"name": "Глава 1", "number": "1"}, files=files).json()

    assert chapter["total_pages"] == 2 and chapter["mangadex_id"] is None
    stored = library.load(tid).chapters[0].pages
    assert [p.index for p in stored] == [0, 1] and stored[0].width == 40

    scans = library.load_scans(tid, chapter["id"])
    assert scans[0][0] == "image/png" and scans[0][1].startswith(b"\x89PNG")  # base64 round-trip

    assert client.get(f"/api/titles/{tid}/chapters/{chapter['id']}/pages/0/original").status_code == 200
    assert client.get(f"/api/titles/{tid}/chapters/{chapter['id']}/pages/9/original").status_code == 404


def test_uploaded_chapter_rejects_non_images(client):
    tid = client.post("/api/titles", data={"name": "Т"}).json()["id"]
    files = [("files", ("notes.txt", b"hello", "text/plain"))]
    assert client.post(f"/api/titles/{tid}/chapters/upload",
                       data={"name": "X"}, files=files).status_code == 400
