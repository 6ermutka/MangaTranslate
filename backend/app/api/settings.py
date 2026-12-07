"""Global preferences: model, translation language, UI language, parallelism."""

from __future__ import annotations

import time

import cv2
import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import llm, prefs, usage
from ..config import settings

router = APIRouter(prefix="/api/settings", tags=["settings"])


class PrefsPatch(BaseModel):
    model: str | None = None
    target_lang: str | None = None
    ui_lang: prefs.UiLang | None = None
    chapter_workers: int | None = None


def _models() -> list[dict]:
    models = [m.model_dump() for m in prefs.MODELS]
    if not any(m["id"] == settings.llm_model for m in models):
        # A model from another provider configured in .env.
        models.insert(0, prefs.ModelInfo(id=settings.llm_model, name=settings.llm_model, cost=0,
                                         note=".env").model_dump())
    return models


def _state() -> dict:
    return {
        "prefs": prefs.current().model_dump(),
        "effective": {"model": prefs.model(), "chapter_workers": prefs.chapter_workers()},
        "defaults": {"model": settings.llm_model, "chapter_workers": settings.chapter_workers},
        "models": _models(),
        "target_langs": prefs.TARGET_LANGS,
        "llm_configured": bool(settings.llm_api_key),
    }


@router.get("")
def read_settings():
    return _state()


@router.put("")
def save_settings(patch: PrefsPatch):
    try:
        prefs.update(**patch.model_dump(exclude_none=True))
    except prefs.PrefsError as e:
        raise HTTPException(400, str(e))
    return _state()


class CheckIn(BaseModel):
    model: str


CHECK_WORDS = ["MANGA", "TRANSLATE", "42"]
CHECK_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}


def _check_image() -> str:
    """A small speech bubble with known text: the model must read it back."""
    img = np.full((240, 420, 3), 255, np.uint8)
    cv2.ellipse(img, (210, 120), (190, 100), 0, 0, 360, (0, 0, 0), 3)
    cv2.putText(img, "MANGA", (120, 105), cv2.FONT_HERSHEY_DUPLEX, 1.4, (0, 0, 0), 3)
    cv2.putText(img, "TRANSLATE 42", (80, 160), cv2.FONT_HERSHEY_DUPLEX, 1.1, (0, 0, 0), 2)
    return llm.image_to_data_url(img, 420)


@router.get("/usage")
def usage_summary():
    """Tokens and cost: today, this month, all time, per model."""
    return usage.summary()


@router.post("/check-model")
async def check_model(payload: CheckIn):
    """One real vision request: can this model see a picture and read it?"""
    started = time.monotonic()
    try:
        result = await llm.complete_json(
            "You read text from images.",
            "Transcribe all text in the speech bubble exactly.",
            _check_image(),
            CHECK_SCHEMA,
            "check",
            model=payload.model,
        )
    except llm.LLMError as e:
        return {"ok": False, "seconds": round(time.monotonic() - started, 1), "error": str(e)[:300]}
    text = str(result.get("text", ""))
    vision = all(w in text.upper() for w in CHECK_WORDS)
    return {
        "ok": vision,
        "seconds": round(time.monotonic() - started, 1),
        "text": text[:200],
        "error": None if vision else "модель ответила, но не прочитала текст с картинки",
    }
