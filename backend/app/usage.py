"""Token usage of every LLM call, so the UI can show what translation costs.

Each successful call appends one JSON line to data/usage.jsonl:
    {"ts", "scope", "model", "input", "cached", "output", "pages"}
`scope` says what the call worked for: "chapter:<title>:<chapter>" or
"project:<id>". It comes from a context variable that the chapter and lab
runners set once; asyncio copies it into every page task they spawn.

"Cost" is tokens × the provider's multiplier for the model (×2 spends the
balance twice as fast as ×1), the unit the provider bills in.
"""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from contextvars import ContextVar
from datetime import datetime
from typing import Any

from . import prefs
from .config import settings

scope: ContextVar[str] = ContextVar("usage_scope", default="")
_lock = threading.Lock()


def _path():
    return settings.data_dir / "usage.jsonl"


def multiplier(model: str) -> float:
    for m in prefs.MODELS:
        if m.id == model:
            return m.cost
    return 1.0  # a model outside the catalog: count raw tokens


def record(model: str, usage: dict[str, Any] | None, pages: int = 1) -> None:
    """Store one call. Understands both Responses and Chat Completions usage."""
    if not usage:
        return
    details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
    entry = {
        "ts": round(time.time(), 1),
        "scope": scope.get(),
        "model": model,
        "input": int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0),
        "cached": int(details.get("cached_tokens", 0) or 0),
        "output": int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0),
        "pages": pages,
    }
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with _lock:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line)


def _entries() -> list[dict[str, Any]]:
    try:
        text = _path().read_text("utf-8")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue  # a torn last line after a crash
    return out


def _empty() -> dict[str, Any]:
    return {"requests": 0, "input": 0, "cached": 0, "output": 0, "tokens": 0, "cost": 0.0, "pages": 0}


def _add(total: dict[str, Any], e: dict[str, Any]) -> None:
    tokens = e["input"] + e["output"]
    total["requests"] += 1
    total["input"] += e["input"]
    total["cached"] += e["cached"]
    total["output"] += e["output"]
    total["tokens"] += tokens
    total["cost"] = round(total["cost"] + tokens * multiplier(e["model"]), 1)
    total["pages"] += e.get("pages", 0)


def summary() -> dict[str, Any]:
    """Totals for today, this month and all time, plus a per-model breakdown."""
    now = datetime.now()
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    month0 = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    out = {"today": _empty(), "month": _empty(), "total": _empty()}
    models: dict[str, dict[str, Any]] = defaultdict(_empty)
    for e in _entries():
        _add(out["total"], e)
        _add(models[e["model"]], e)
        if e["ts"] >= month0:
            _add(out["month"], e)
        if e["ts"] >= day0:
            _add(out["today"], e)
    return {
        **out,
        "models": [{"model": k, "multiplier": multiplier(k), **v} for k, v in
                   sorted(models.items(), key=lambda kv: -kv[1]["cost"])],
    }


def by_scope(prefix: str) -> dict[str, dict[str, Any]]:
    """Totals per scope starting with `prefix` (e.g. every chapter of a title)."""
    out: dict[str, dict[str, Any]] = defaultdict(_empty)
    for e in _entries():
        if e["scope"].startswith(prefix):
            _add(out[e["scope"]], e)
    return dict(out)


def per_page(model: str) -> float:
    """Average tokens one chapter page took with this model so far (0: no data)."""
    tokens = pages = 0
    for e in _entries():
        if e["model"] == model and e["scope"].startswith("chapter:"):
            tokens += e["input"] + e["output"]
            pages += e.get("pages", 0)
    return tokens / pages if pages else 0.0


def estimate(pages: int, model: str | None = None) -> dict[str, Any] | None:
    """Expected tokens and cost for translating `pages` chapter pages."""
    model = model or prefs.model()
    avg = per_page(model)
    if not avg or not pages:
        return None
    tokens = round(avg * pages)
    return {"model": model, "tokens": tokens, "cost": round(tokens * multiplier(model), 1)}
