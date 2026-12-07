"""MangaDex API client: title metadata, chapter feed, page downloads.

Only the public API is used. Requests are throttled to stay under the
documented 5 requests/second limit.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

import httpx

from .config import settings

ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
MIN_INTERVAL = 0.22  # ≈4.5 requests/second


class MangaDexError(RuntimeError):
    pass


_client: httpx.AsyncClient | None = None
_last_call = 0.0
_gate = asyncio.Lock()


def client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=30.0,
            follow_redirects=True,
            headers={"User-Agent": settings.mangadex_user_agent},
        )
    return _client


async def aclose() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def parse_id(url_or_id: str) -> str:
    """Accept a MangaDex title URL, chapter URL or a bare UUID."""
    match = ID_RE.search(url_or_id or "")
    if not match:
        raise MangaDexError("Не удалось найти id MangaDex в ссылке")
    return match.group(0).lower()


async def _get_json(path: str, params: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    global _last_call
    async with _gate:
        wait = MIN_INTERVAL - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        _last_call = time.monotonic()
        resp = await client().get(
            settings.mangadex_api.rstrip("/") + path, params=tuple(params or ())
        )
    if resp.status_code == 404:
        raise MangaDexError("MangaDex: не найдено (404)")
    if resp.status_code == 429:
        await asyncio.sleep(2.0)
        raise MangaDexError("MangaDex: превышен лимит запросов, повторите")
    if resp.status_code >= 400:
        raise MangaDexError(f"MangaDex {resp.status_code}: {resp.text[:200]}")
    return resp.json()


def _localized(values: dict[str, str] | None, prefer: tuple[str, ...]) -> str:
    if not values:
        return ""
    for key in prefer:
        if values.get(key):
            return values[key]
    return next(iter(values.values()), "")


async def download(url: str) -> bytes:
    resp = await client().get(url)
    if resp.status_code >= 400:
        raise MangaDexError(f"Не удалось скачать страницу: {resp.status_code}")
    return resp.content


def _clean_description(text: str) -> str:
    """MangaDex descriptions are Markdown-ish; show them as plain text."""
    text = text or ""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [link text](url)
    text = re.sub(r"^[#>*_\-]{2,}\s*$", "", text, flags=re.M)  # --- *** ###
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


async def title_info(manga_id: str) -> dict[str, Any]:
    data = await _get_json(
        f"/manga/{manga_id}",
        [("includes[]", "author"), ("includes[]", "artist"), ("includes[]", "cover_art")],
    )
    node = data.get("data") or {}
    attrs = node.get("attributes") or {}
    title = _localized(attrs.get("title"), ("en", "ja-ro", "ja", "ru"))
    description = _clean_description(_localized(attrs.get("description"), ("en", "ja-ro", "ru")))

    author = ""
    cover_file = ""
    for rel in node.get("relationships") or []:
        rel_attrs = rel.get("attributes") or {}
        if rel.get("type") == "author" and not author:
            author = rel_attrs.get("name", "")
        if rel.get("type") == "cover_art" and not cover_file:
            cover_file = rel_attrs.get("fileName", "")

    cover_bytes = None
    if cover_file:
        url = f"{settings.mangadex_uploads.rstrip('/')}/covers/{manga_id}/{cover_file}.512.jpg"
        try:
            cover_bytes = await download(url)
        except MangaDexError:
            cover_bytes = None

    if not title:
        raise MangaDexError("У тайтла на MangaDex нет названия")

    return {
        "mangadex_id": manga_id,
        "name": title,
        "author": author,
        "description": description,
        "cover_bytes": cover_bytes,
        "cover_ext": ".jpg" if cover_bytes else "",
    }


async def chapter_list(
    manga_id: str, lang: str | None = None, include_external: bool = False
) -> list[dict[str, Any]]:
    """Chapters of a title. MangaDex reads includeExternalUrl=1 as "external
    links only", so `include_external=True` returns just those, not both."""
    # None: the default language from .env; "": every language.
    if lang is None:
        lang = settings.mangadex_lang
    # Hosted chapter pages first: an external-only feed cannot be translated,
    # but it must not look like "the title has no chapters" either.
    params: list[tuple[str, str]] = [
        ("order[volume]", "asc"),
        ("order[chapter]", "asc"),
        ("limit", "500"),
        ("includeExternalUrl", "1" if include_external else "0"),
        ("includes[]", "scanlation_group"),
    ]
    if lang:
        params.append(("translatedLanguage[]", lang))
    out: list[dict[str, Any]] = []
    offset = 0
    while True:
        data = await _get_json(
            f"/manga/{manga_id}/feed",
            [*params, ("offset", str(offset))],
        )
        batch = data.get("data") or []
        for node in batch:
            attrs = node.get("attributes") or {}
            groups = [
                (rel.get("attributes") or {}).get("name", "")
                for rel in node.get("relationships") or []
                if rel.get("type") == "scanlation_group"
            ]
            out.append(
                {
                    "id": node.get("id"),
                    "number": (attrs.get("chapter") or "").strip(),
                    "title": (attrs.get("title") or "").strip(),
                    "language": attrs.get("translatedLanguage") or lang,
                    "pages": int(attrs.get("pages") or 0),
                    "volume": (attrs.get("volume") or "").strip(),
                    "publish_at": attrs.get("publishAt") or "",
                    "external": bool(attrs.get("externalUrl")),
                    "external_url": attrs.get("externalUrl") or "",
                    "group": ", ".join(g for g in groups if g),
                }
            )
        total = int(data.get("total") or 0)
        offset += len(batch)
        if not batch or offset >= total:
            break
    return out


async def chapter_pages(chapter_id: str, data_saver: bool = False) -> list[str]:
    data = await _get_json(f"/at-home/server/{chapter_id}")
    base = (data.get("baseUrl") or "").rstrip("/")
    chapter = data.get("chapter") or {}
    page_hash = chapter.get("hash") or ""
    files = chapter.get("dataSaver" if data_saver else "data") or []
    prefix = "data-saver" if data_saver else "data"
    if not base or not files:
        raise MangaDexError("MangaDex: у главы нет доступных страниц")
    return [f"{base}/{prefix}/{page_hash}/{name}" for name in files]
