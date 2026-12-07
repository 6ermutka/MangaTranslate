"""User preferences changed from the UI: model, languages, parallelism.

They live in data/settings.json and apply to every pipeline at once — the lab,
chapter translation and the reader. `.env` only provides the defaults (and the
API key, which is never exposed or stored here).
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from .config import settings

UiLang = Literal["ru", "en"]

# Languages the translation can be written in. Each needs a font with its
# letters (see typesetter.LANG_SAMPLES), so the list is deliberately closed.
TARGET_LANGS: dict[str, str] = {
    "ru": "Русский", "uk": "Українська", "en": "English", "es": "Español",
    "de": "Deutsch", "fr": "Français", "pt": "Português", "it": "Italiano",
    "pl": "Polski", "tr": "Türkçe",
}


class ModelInfo(BaseModel):
    id: str
    name: str
    cost: float  # provider's token multiplier: ×2 spends the balance twice as fast
    vision: bool = True  # reads images: required, recognition is a vision call
    available: bool = True
    note: str = ""


# Catalog of the default provider (codex.sale). Checked on 2026-12-08: every
# model below read a test manga page (gpt-5.5 was retired and is not listed).
MODELS: list[ModelInfo] = [
    ModelInfo(id="gpt-6.2-sol", name="GPT-6.2 Sol", cost=4),
    ModelInfo(id="gpt-6.2-astra", name="GPT-6.2 Astra", cost=8.5, note="медленная, ~25 с на страницу"),
    ModelInfo(id="gpt-6.1-sol", name="GPT-6.1 Sol", cost=4),
    ModelInfo(id="gpt-6.1-terra", name="GPT-6.1 Terra", cost=1.5),
    ModelInfo(id="gpt-6-astra", name="GPT-6 Astra", cost=11.25, note="медленная, ~30 с на страницу"),
    ModelInfo(id="gpt-6-sol", name="GPT-6 Sol", cost=3.8),
    ModelInfo(id="gpt-6-luna", name="GPT-6 Luna", cost=0.8, note="дешёвая, но медленная"),
    ModelInfo(id="gpt-5.6-sol", name="GPT-5.6 Sol", cost=4.5),
    ModelInfo(id="gpt-5.6-terra", name="GPT-5.6 Terra", cost=1.5),
    ModelInfo(id="gpt-5.6-luna", name="GPT-5.6 Luna", cost=0.9),
]


class Prefs(BaseModel):
    model: str = ""  # empty: LLM_MODEL from .env
    target_lang: str = "ru"
    ui_lang: UiLang = "ru"
    chapter_workers: int = Field(0, ge=0, le=8)  # 0: CHAPTER_WORKERS from .env


class PrefsError(ValueError):
    pass


_lock = threading.Lock()
_cached: Prefs | None = None


def _path():
    return settings.data_dir / "settings.json"


def current() -> Prefs:
    global _cached
    with _lock:
        if _cached is None:
            try:
                _cached = Prefs.model_validate_json(_path().read_text("utf-8"))
            except (OSError, ValidationError, ValueError):
                _cached = Prefs()
        return _cached


def update(**changes) -> Prefs:
    global _cached
    merged = current().model_dump() | {k: v for k, v in changes.items() if v is not None}
    try:
        prefs = Prefs.model_validate(merged)
    except ValidationError as e:
        raise PrefsError(e.errors()[0]["msg"]) from e
    if prefs.target_lang not in TARGET_LANGS:
        raise PrefsError(f"unsupported target language: {prefs.target_lang}")
    if prefs.model and not any(m.id == prefs.model and m.available for m in MODELS) and not _is_custom(prefs.model):
        raise PrefsError(f"model is not available: {prefs.model}")
    with _lock:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(prefs.model_dump(), f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        _cached = prefs
    return prefs


def _is_custom(model: str) -> bool:
    """A model outside the catalog is allowed when it is the one set in .env
    (another provider, a local Ollama model)."""
    return model == settings.llm_model


def model() -> str:
    return current().model or settings.llm_model


def target_lang() -> str:
    return current().target_lang


def chapter_workers() -> int:
    return current().chapter_workers or settings.chapter_workers


def reset_cache() -> None:
    global _cached
    with _lock:
        _cached = None
