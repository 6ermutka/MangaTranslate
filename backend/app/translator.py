"""Page translation in two passes.

Pass 1 (vision): read every box, label its type, who says it and their gender.
Pass 2 (text):  translate the recognized lines using chapter memory. The page
image is not sent again unless `LLM_TRANSLATE_WITH_IMAGE` is on — it doubles
the cost of every page and the picture adds little once the text and speaker
are known.

Gender matters for Russian: past-tense verbs, short adjectives and
participles agree with the speaker ("я пришёл / я пришла") and the
addressee ("ты готов / ты готова").
"""

from __future__ import annotations

import cv2
import numpy as np

from .config import settings
from .llm import complete_json, image_to_data_url
from .models import Character, Gender, Page, Project

LANG_NAMES = {
    "en": "English", "ja": "Japanese", "ja-ro": "romanized Japanese", "ko": "Korean",
    "ko-ro": "romanized Korean", "zh": "Chinese", "zh-hk": "Traditional Chinese",
    "ru": "Russian", "uk": "Ukrainian", "es": "Spanish", "es-la": "Latin American Spanish",
    "pt": "Portuguese", "pt-br": "Brazilian Portuguese", "fr": "French", "de": "German",
    "it": "Italian", "pl": "Polish", "tr": "Turkish", "id": "Indonesian", "vi": "Vietnamese",
    "th": "Thai", "ar": "Arabic", "auto": "the original language",
}

GENDERS = ["female", "male", "neutral", "unknown"]
KINDS = ["speech", "thought", "narration", "sfx", "sign"]

RECOGNIZE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["regions"],
    "properties": {
        "regions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "source", "speaker", "gender", "addressee_gender", "kind"],
                "properties": {
                    "id": {"type": "integer"},
                    "source": {"type": "string"},
                    "speaker": {"type": "string"},
                    "gender": {"type": "string", "enum": GENDERS},
                    "addressee_gender": {"type": "string", "enum": GENDERS},
                    "kind": {"type": "string", "enum": KINDS},
                },
            },
        },
    },
}

TRANSLATE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["regions", "characters", "summary"],
    "properties": {
        "regions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "translation"],
                "properties": {
                    "id": {"type": "integer"},
                    "translation": {"type": "string"},
                },
            },
        },
        "characters": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "gender", "notes"],
                "properties": {
                    "name": {"type": "string"},
                    "gender": {"type": "string", "enum": GENDERS},
                    "notes": {"type": "string"},
                },
            },
        },
        "summary": {"type": "string"},
    },
}

RECOGNIZE_SYSTEM = """You are a professional manga translator and letterer's assistant.
You get one comic page with numbered red boxes around every piece of text.

For each box:
1. source: transcribe the text exactly as printed (fix only obvious OCR-style line breaks).
2. kind: speech, thought (cloud bubble / inner monologue), narration (caption box), sfx (sound effect), sign (text in the scene).
3. speaker: who says it. Use the character's name when known from the page or the chapter memory, otherwise a short description ("old man", "girl in uniform"). Use the bubble tail, panel position and who is drawn nearby.
4. gender: grammatical gender of the speaker: female, male, neutral (creature, robot, "it", a group), or unknown.
5. addressee_gender: gender of the person being spoken to, when it matters.

Rules:
- Lettering in ALL CAPS is a comics convention, not shouting.
- Return one entry for every box id, even if a box is empty (then source is "").
Return JSON only."""

TRANSLATE_SYSTEM = """You are a professional manga translator.
You get the text already recognized on one comic page, one line per box, with
the speaker and their gender. Translate every line.

Rules:
- Natural {target} that a native reader would write, not a word-for-word copy.
- Keep emotion and punctuation: "...", "!?", "—", "~", "♡".
- Keep character names consistent with the chapter memory. Do not translate names.
- Keep translations about as long as the source so they fit the bubble.
- sfx: translate only if it is a plain word; otherwise return it unchanged.
- Return one entry for every box id.
- characters: everyone who speaks or is named on this page, with gender and a short note.
- summary: one or two sentences about what happens on this page, for the next page's context.

{target_rules}
Return JSON only."""

RU_RULES = """Russian specifics:
- Agree past-tense verbs, short adjectives and participles with the speaker's gender ("я сказал / я сказала", "я готов / я готова") and with the addressee's when speaking to them ("ты пришёл / ты пришла").
- For neutral speakers (creatures, "it") use neuter or rephrase to avoid gendered forms.
- Pick ты/вы by relationship: friends and family "ты", strangers and superiors "вы".
- Honorifics (-san, -kun, -chan, senpai) stay as in the source if present.
- Use «ёлочки» for quotes and an em dash — for pauses."""

# One vision pass that reads the page and translates it in the same request.
# Used by the chapter pipeline: halves the number of LLM round-trips per page.
COMBINED_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["regions", "characters", "summary"],
    "properties": {
        "regions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "source", "translation", "speaker", "gender", "addressee_gender", "kind"],
                "properties": {
                    "id": {"type": "integer"},
                    "source": {"type": "string"},
                    "translation": {"type": "string"},
                    "speaker": {"type": "string"},
                    "gender": {"type": "string", "enum": GENDERS},
                    "addressee_gender": {"type": "string", "enum": GENDERS},
                    "kind": {"type": "string", "enum": KINDS},
                },
            },
        },
        "characters": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "gender", "notes"],
                "properties": {
                    "name": {"type": "string"},
                    "gender": {"type": "string", "enum": GENDERS},
                    "notes": {"type": "string"},
                },
            },
        },
        "summary": {"type": "string"},
    },
}

COMBINED_SYSTEM = """You are a professional manga translator working straight from the page.
You get one comic page with numbered red boxes around every piece of text.

For each box return:
1. source: transcribe the text exactly as printed (fix only obvious OCR-style line breaks).
2. translation: natural {target} that a native reader would write, not a word-for-word copy.
3. kind: speech, thought (cloud bubble / inner monologue), narration (caption box), sfx (sound effect), sign (text in the scene).
4. speaker: who says it. Use the character's name when known from the page or the chapter memory, otherwise a short description ("old man", "girl in uniform"). Use the bubble tail, panel position and who is drawn nearby.
5. gender: grammatical gender of the speaker: female, male, neutral (creature, robot, "it", a group), or unknown.
6. addressee_gender: gender of the person being spoken to, when it matters.

{target_rules}
Translation rules:
- Keep emotion and punctuation: "...", "!?", "—", "~", "♡".
- Lettering in ALL CAPS is a comics convention, not shouting.
- Keep character names consistent with the chapter memory. Do not translate names.
- Keep translations about as long as the source so they fit the bubble.
- sfx: translate only if it is a plain word; otherwise return it unchanged.
- Return one entry for every box id, even if a box is empty (then source and translation are "").
- characters: everyone who speaks or is named on this page, with gender and a short note.
- summary: one or two sentences about what happens on this page, for the next page's context.

Return JSON only."""


def _memory(project: Project, page_index: int) -> str:
    lines: list[str] = []
    if project.characters:
        lines.append("Known characters:")
        lines += [f"- {c.name}: {c.gender}{'; ' + c.notes if c.notes else ''}" for c in project.characters]
    if project.glossary:
        lines.append("Glossary (always use these translations):")
        lines += [f"- {k} → {v}" for k, v in project.glossary.items()]
    prev = [p for p in project.pages if p.index < page_index and p.status == "translated"]
    summaries = [f"- p{p.index + 1}: {p.summary}" for p in prev[-6:] if p.summary]
    if summaries:
        lines.append("Story so far:")
        lines += summaries
    if prev:
        tail = [r for r in prev[-1].regions if r.translation][-6:]
        if tail:
            lines.append("Last lines of the previous page:")
            lines += [f"- {r.speaker}: {r.source} → {r.translation}" for r in tail]
    return "\n".join(lines) or "This is the first page of the chapter."


def annotate(image_bgr: np.ndarray, page: Page, show_text: bool = False) -> np.ndarray:
    img = image_bgr.copy()
    scale = max(1, round(max(img.shape[:2]) / 1200))
    h, _w = img.shape[:2]
    for r in page.regions:
        x1, y1, x2, y2 = r.box
        cv2.rectangle(img, (x1, y1), (x2, y2), (0, 0, 230), 2 * scale)
        label = str(r.id)
        if show_text and r.source:
            label = f"{r.id}: {r.source[:20]}"
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.7 * scale, 2 * scale)
        # Keep the badge inside the page and off the lettering it marks.
        by = y1 - th - 8
        if by < 0:
            by = min(h - th - 8, y2 + 2)
        cv2.rectangle(img, (x1, by), (x1 + tw + 8, by + th + 8), (0, 0, 230), -1)
        cv2.putText(img, label, (x1 + 4, by + th + 2), cv2.FONT_HERSHEY_SIMPLEX,
                    0.7 * scale, (255, 255, 255), 2 * scale, cv2.LINE_AA)
    return img


async def recognize_page(project: Project, page: Page, image_bgr: np.ndarray) -> None:
    """Vision pass: read the text and work out who says it."""
    if not page.regions:
        return

    source = LANG_NAMES.get(project.source_lang, project.source_lang)
    user = (
        f"Recognize text from {source} on this page.\n"
        f"Boxes on the page: {', '.join(str(r.id) for r in page.regions)}.\n\n"
        f"Chapter memory:\n{_memory(project, page.index)}"
    )

    data = await complete_json(
        RECOGNIZE_SYSTEM,
        user,
        image_to_data_url(annotate(image_bgr, page), settings.llm_image_side),
        RECOGNIZE_SCHEMA,
        "manga_ocr",
    )

    by_id = {int(r["id"]): r for r in data.get("regions", []) if "id" in r}
    for region in page.regions:
        got = by_id.get(region.id)
        if not got:
            continue
        region.source = got.get("source", "").strip()
        speaker = got.get("speaker", "unknown")
        region.speaker = speaker.strip() or "unknown"
        region.gender = got.get("gender") if got.get("gender") in GENDERS else "unknown"
        ag = got.get("addressee_gender")
        region.addressee_gender = ag if ag in GENDERS else "unknown"
        if got.get("kind") in KINDS:
            region.kind = got["kind"]


async def recognize_and_translate_page(project: Project, page: Page, image_bgr: np.ndarray) -> None:
    """One vision pass: read every box and translate it in the same request.

    The chapter pipeline uses this to halve the number of LLM round-trips per
    page. The lab keeps the two strict passes so a page can be re-translated
    without sending the image again.
    """
    if not page.regions:
        return

    source = LANG_NAMES.get(project.source_lang, project.source_lang)
    target = LANG_NAMES.get(project.target_lang, project.target_lang)
    system = COMBINED_SYSTEM.replace("{target}", target).replace(
        "{target_rules}", RU_RULES if project.target_lang == "ru" else ""
    )
    user = (
        f"Recognize text from {source} and translate it to {target}.\n"
        f"Boxes on the page: {', '.join(str(r.id) for r in page.regions)}.\n\n"
        f"Chapter memory:\n{_memory(project, page.index)}"
    )

    data = await complete_json(
        system,
        user,
        image_to_data_url(annotate(image_bgr, page), settings.llm_image_side),
        COMBINED_SCHEMA,
        "manga_page",
    )

    by_id = {int(r["id"]): r for r in data.get("regions", []) if "id" in r}
    for region in page.regions:
        got = by_id.get(region.id)
        if not got:
            continue
        region.source = got.get("source", "").strip()
        region.translation = got.get("translation", "").strip()
        speaker = got.get("speaker", "unknown")
        region.speaker = speaker.strip() or "unknown"
        region.gender = got.get("gender") if got.get("gender") in GENDERS else "unknown"
        ag = got.get("addressee_gender")
        region.addressee_gender = ag if ag in GENDERS else "unknown"
        if got.get("kind") in KINDS:
            region.kind = got["kind"]

    page.summary = data.get("summary", "").strip()
    _merge_characters(project, data.get("characters", []))


async def translate_regions(
    project: Project, page: Page, image_bgr: np.ndarray | None = None
) -> None:
    """Text pass: translate the recognized lines with chapter memory."""
    if not page.regions or not any(r.source for r in page.regions):
        page.summary = ""
        return

    target = LANG_NAMES.get(project.target_lang, project.target_lang)
    system = TRANSLATE_SYSTEM.replace("{target}", target).replace(
        "{target_rules}", RU_RULES if project.target_lang == "ru" else ""
    )

    lines = []
    for r in page.regions:
        if not r.source:
            continue
        lines.append(
            f"[{r.id}] kind={r.kind}; speaker={r.speaker}; gender={r.gender}; "
            f"addressee_gender={r.addressee_gender}\n    {r.source}"
        )
    user = (
        f"Translate the following lines to {target}.\n\n"
        f"Boxes on the page: {', '.join(str(r.id) for r in page.regions)}.\n\n"
        f"Lines:\n" + "\n".join(lines) + f"\n\nChapter memory:\n{_memory(project, page.index)}"
    )
    image_url = None
    if settings.llm_translate_with_image and image_bgr is not None:
        image_url = image_to_data_url(annotate(image_bgr, page, show_text=True), settings.llm_image_side)

    data = await complete_json(system, user, image_url, TRANSLATE_SCHEMA, "manga_page")

    by_id = {int(r["id"]): r for r in data.get("regions", []) if "id" in r}
    for region in page.regions:
        got = by_id.get(region.id)
        if got:
            region.translation = got.get("translation", "").strip()
    page.summary = data.get("summary", "").strip()
    _merge_characters(project, data.get("characters", []))


def _merge_characters(project: Project, found: list[dict]) -> None:
    known = {c.name.lower(): c for c in project.characters}
    for c in found:
        name = (c.get("name") or "").strip()
        if not name:
            continue
        existing = known.get(name.lower())
        raw_gender = c.get("gender")
        gender: Gender = raw_gender if raw_gender in GENDERS else "unknown"
        if existing:
            # The user's manual choice wins; only fill in what is still unknown
            if existing.gender == "unknown":
                existing.gender = gender
            if not existing.notes:
                existing.notes = c.get("notes", "")
        else:
            ch = Character(name=name, gender=gender, notes=c.get("notes", ""))
            project.characters.append(ch)
            known[name.lower()] = ch
