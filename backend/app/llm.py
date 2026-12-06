"""Client for codex.sale (OpenAI-compatible Responses API)."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import re
from typing import Any

import cv2
import httpx
import numpy as np

from .config import settings

log = logging.getLogger("llm")

RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
_MAX_BACKOFF = 20.0
# "Too many requests at once" from the provider, not "too many requests per
# second". Waiting a couple of seconds while the other requests are still in
# flight just burns attempts, so this one gets a longer wait and more tries.
CONCURRENCY_CODE = "gateway_concurrency_limit"
CONCURRENCY_BACKOFF = 5.0
CONCURRENCY_MAX_BACKOFF = 60.0
CONCURRENCY_ATTEMPTS = 5


class LLMError(RuntimeError):
    pass


_client: httpx.AsyncClient | None = None
_limiter: asyncio.Semaphore | None = None


def client() -> httpx.AsyncClient:
    """One shared client: keeps connections alive across the whole chapter."""
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=settings.codex_timeout)
    return _client


def limiter() -> asyncio.Semaphore:
    """One budget of in-flight requests shared by every chapter and page."""
    global _limiter
    if _limiter is None:
        _limiter = asyncio.Semaphore(max(1, settings.codex_concurrency))
    return _limiter


async def aclose() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def image_to_data_url(image_bgr: np.ndarray, max_side: int, quality: int | None = None) -> str:
    quality = settings.llm_image_quality if quality is None else quality
    h, w = image_bgr.shape[:2]
    if max(h, w) > max_side:
        s = max_side / max(h, w)
        image_bgr = cv2.resize(image_bgr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise LLMError("could not encode image")
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


def _output_text(data: dict[str, Any]) -> str:
    if isinstance(data.get("output_text"), str):
        return data["output_text"]
    parts: list[str] = []
    for item in data.get("output", []):
        for c in item.get("content", []) or []:
            if c.get("type") in ("output_text", "text") and c.get("text"):
                parts.append(c["text"])
    return "".join(parts)


def _parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise LLMError(f"no JSON in model output: {text[:200]!r}")
    return json.loads(text[start : end + 1])


def _error_code(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except (ValueError, json.JSONDecodeError):
        return ""
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    if isinstance(error, dict) and error.get("code"):
        return str(error["code"])
    return str(body.get("code") or "")


def _retry_delay(resp: httpx.Response | None, attempt: int, code: str = "") -> float:
    if resp is not None:
        retry_after = resp.headers.get("retry-after")
        if retry_after:
            try:
                return min(_MAX_BACKOFF, max(0.0, float(retry_after)))
            except ValueError:
                pass
    if code == CONCURRENCY_CODE:
        return min(CONCURRENCY_MAX_BACKOFF, CONCURRENCY_BACKOFF * (2**attempt)) + random.uniform(0, 1.0)
    return min(_MAX_BACKOFF, 1.5 * (2**attempt)) + random.uniform(0, 0.5)


def _schema_prompt(system: str, schema: dict[str, Any]) -> str:
    return (
        f"{system}\n\n"
        "Respond with a single JSON object and nothing else. It must match this JSON Schema:\n"
        f"{json.dumps(schema, ensure_ascii=False)}"
    )


async def complete_json(
    system: str,
    user_text: str,
    image_url: str | None,
    schema: dict[str, Any],
    schema_name: str = "result",
) -> dict[str, Any]:
    if not settings.codex_api_key:
        raise LLMError("CODEX_API_KEY is not set in backend/.env")

    content: list[dict[str, Any]] = [{"type": "input_text", "text": user_text}]
    if image_url:
        content.append({"type": "input_image", "image_url": image_url})
    body: dict[str, Any] = {
        "model": settings.codex_model,
        "instructions": system,
        "input": [{"role": "user", "content": content}],
        "text": {
            "format": {"type": "json_schema", "name": schema_name, "schema": schema, "strict": True}
        },
    }
    headers = {"Authorization": f"Bearer {settings.codex_api_key}"}
    url = settings.codex_base_url.rstrip("/") + "/responses"

    attempts = max(1, settings.codex_retries)
    last_error: Exception | None = None
    attempt = 0
    while attempt < attempts:
        try:
            async with limiter():  # one shared budget of in-flight requests
                resp = await client().post(url, json=body, headers=headers)
        except httpx.HTTPError as e:  # network hiccup: retry like a 5xx
            last_error = LLMError(f"codex.sale request failed: {e}")
            if attempt < attempts - 1:
                await asyncio.sleep(_retry_delay(None, attempt))
                attempt += 1
                continue
            raise last_error from e

        if resp.status_code == 400 and "text" in body:
            # Proxy may not support structured outputs: keep the schema in the
            # prompt so the model still knows what to produce.
            body.pop("text")
            body["instructions"] = _schema_prompt(system, schema)
            last_error = LLMError(f"codex.sale 400: {resp.text[:300]}")
            if attempt < attempts - 1:
                await asyncio.sleep(0.2)
                attempt += 1
                continue

        if resp.status_code in RETRY_STATUS:
            code = _error_code(resp)
            if code == CONCURRENCY_CODE:
                # Retrying a "too many requests in flight" error with the usual
                # 1.5s wait only re-collides; give it longer pauses and more tries.
                attempts = max(attempts, CONCURRENCY_ATTEMPTS)
            if attempt < attempts - 1:
                delay = _retry_delay(resp, attempt, code)
                if code == CONCURRENCY_CODE:
                    log.info(
                        "codex.sale 429 (лимит одновременных запросов): повтор %d/%d через %.1fс",
                        attempt + 1, attempts - 1, delay,
                    )
                last_error = LLMError(f"codex.sale {resp.status_code}: {resp.text[:300]}")
                await asyncio.sleep(delay)
                attempt += 1
                continue

        if resp.status_code >= 400:
            raise LLMError(f"codex.sale {resp.status_code}: {resp.text[:300]}")

        try:
            return _parse_json(_output_text(resp.json()))
        except (json.JSONDecodeError, LLMError) as e:
            last_error = e
            if attempt < attempts - 1:
                await asyncio.sleep(_retry_delay(None, attempt))
                attempt += 1
                continue
            raise

        attempt += 1

    raise last_error or LLMError("codex.sale: no usable response")
