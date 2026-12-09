"""Data model of a translation project. Stored as JSON on disk."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Box = tuple[int, int, int, int]  # x1, y1, x2, y2 in page pixels
Gender = Literal["female", "male", "neutral", "unknown"]
Kind = Literal["speech", "thought", "narration", "sfx", "sign"]
PageStatus = Literal["new", "detected", "recognized", "cleaned", "translated", "error"]


class Region(BaseModel):
    id: int
    box: Box  # text box
    bubble: Box | None = None  # enclosing bubble, if any
    source: str = ""
    translation: str = ""
    speaker: str = "unknown"
    gender: Gender = "unknown"
    addressee_gender: Gender = "unknown"
    kind: Kind = "speech"
    # Degrees, clockwise, applied by the typesetter. Set by hand in the reader:
    # a box turned 360° reads like an upright one, 90° runs along a strip.
    rotation: float = 0.0


class Page(BaseModel):
    index: int
    file: str
    width: int
    height: int
    status: PageStatus = "new"
    error: str | None = None
    summary: str = ""
    regions: list[Region] = Field(default_factory=list)
    # sha256 of the source image bytes; remote pages are re-downloaded and
    # checked against it instead of being stored on disk
    image_hash: str = ""


class Character(BaseModel):
    name: str
    gender: Gender = "unknown"
    notes: str = ""


class Project(BaseModel):
    id: str
    title: str
    source_lang: str = "en"
    target_lang: str = "ru"
    created_at: float
    pages: list[Page] = Field(default_factory=list)
    characters: list[Character] = Field(default_factory=list)
    glossary: dict[str, str] = Field(default_factory=dict)
    running: bool = False


class Chapter(BaseModel):
    id: str
    name: str
    project_id: str | None = None
    created_at: float
    # MangaDex-backed chapters: the id lets us re-download the pages, the pages
    # list keeps hashes and translated regions instead of images.
    mangadex_id: str | None = None
    number: str = ""
    language: str = ""  # language of the MangaDex scan we translate from
    target_lang: str = ""  # language of the translation; empty = "ru" (older chapters)
    total_pages: int = 0
    status: Literal["new", "translating", "translated", "error"] = "new"
    error: str | None = None
    pages: list[Page] = Field(default_factory=list)


class Title(BaseModel):
    id: str
    name: str
    author: str = ""
    description: str = ""
    cover: str | None = None  # file name inside the title directory
    created_at: float
    mangadex_id: str | None = None
    source_lang: str = "en"
    # Shared by every chapter: terms translated the same way everywhere, and
    # characters (with gender) learned in earlier chapters.
    glossary: dict[str, str] = Field(default_factory=dict)
    characters: list[Character] = Field(default_factory=list)
    chapters: list[Chapter] = Field(default_factory=list)
    # Font file used to letter this title's pages; empty = pick by language.
    font: str = ""
