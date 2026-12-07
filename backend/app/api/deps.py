"""Shared lookups and the mapping of domain errors to HTTP responses.

Endpoints raise domain exceptions freely; `install_error_handlers` turns them
into consistent HTTP errors, so routes do not repeat try/except blocks.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from .. import chapters, library, mangadex, store
from ..models import Page, Project, Title

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

# Everything that means "the JSON on disk for this id is missing or unreadable".
_LOAD_ERRORS = (FileNotFoundError, ValueError, OSError, ValidationError, json.JSONDecodeError)


def get_project(pid: str) -> Project:
    try:
        return store.load(pid)
    except _LOAD_ERRORS:
        raise HTTPException(404, "project not found")


def get_title(tid: str) -> Title:
    try:
        return library.load(tid)
    except _LOAD_ERRORS:
        raise HTTPException(404, "title not found")


def get_page(p: Project, index: int) -> Page:
    if not 0 <= index < len(p.pages):
        raise HTTPException(404, "page not found")
    return p.pages[index]


def natural_key(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


@contextmanager
def not_found(what: str, *errors: type[Exception]) -> Iterator[None]:
    """Turn lookup errors inside the block into a 404 with a readable message."""
    caught = errors or (FileNotFoundError, ValueError)
    try:
        yield
    except caught:
        raise HTTPException(404, what)


def _error(status: int, fixed: str | None = None):
    async def handler(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": fixed or str(exc)}, status_code=status)

    return handler


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(library.LibraryError, _error(400))
    app.add_exception_handler(chapters.PageChanged, _error(409))
    app.add_exception_handler(chapters.ChapterBusy, _error(409))
    app.add_exception_handler(chapters.PageMissing, _error(404))
    app.add_exception_handler(mangadex.MangaDexError, _error(502))
    app.add_exception_handler(FileNotFoundError, _error(404, "not found"))
