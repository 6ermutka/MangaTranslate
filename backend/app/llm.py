"""Client for any OpenAI-compatible LLM provider.

Two wire formats are supported (settings.llm_api):
- "responses": POST /responses, the OpenAI Responses API (codex.sale, OpenAI);
- "chat":      POST /chat/completions, understood by almost every provider
               and local server (Ollama, LM Studio, vLLM, OpenRouter, ...).
"""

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

from . import prefs, usage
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
        _client = httpx.AsyncClient(timeout=settings.llm_timeout)
    return _client


def limiter() -> asyncio.Semaphore:
    """One budget of in-flight requests shared by every chapter and page."""
    global _limiter
    if _limiter is None:
        _limiter = asyncio.Semaphore(max(1, settings.llm_concurrency))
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
    choices = data.get("choices")
    if isinstance(choices, list) and choices:  # chat/completions
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            return "".join(c.get("text", "") for c in content if isinstance(c, dict))
        return content or ""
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


def _build_request(
    system: str,
    user_text: str,
    image_url: str | None,
    schema: dict[str, Any],
    schema_name: str,
    model: str | None = None,
) -> tuple[str, dict[str, Any]]:
    base = settings.llm_base_url.rstrip("/")
    if settings.llm_api == "chat":
        content: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
        if image_url:
            content.append({"type": "image_url", "image_url": {"url": image_url}})
        return base + "/chat/completions", {
            "model": model or prefs.model(),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            },
        }

    content = [{"type": "input_text", "text": user_text}]
    if image_url:
        content.append({"type": "input_image", "image_url": image_url})
    return base + "/responses", {
        "model": model or prefs.model(),
        "instructions": system,
        "input": [{"role": "user", "content": content}],
        "text": {"format": {"type": "json_schema", "name": schema_name, "schema": schema, "strict": True}},
    }


def _has_structured_output(body: dict[str, Any]) -> bool:
    return "text" in body or "response_format" in body


def _drop_structured_output(body: dict[str, Any], system_with_schema: str) -> None:
    if "response_format" in body:
        body.pop("response_format")
        body["messages"][0]["content"] = system_with_schema
    else:
        body.pop("text", None)
        body["instructions"] = system_with_schema


async def complete_json(
    system: str,
    user_text: str,
    image_url: str | None,
    schema: dict[str, Any],
    schema_name: str = "result",
    model: str | None = None,
) -> dict[str, Any]:
    if not settings.llm_api_key:
        raise LLMError("LLM_API_KEY is not set in backend/.env")

    url, body = _build_request(system, user_text, image_url, schema, schema_name, model)
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}

    attempts = max(1, settings.llm_retries)
    last_error: Exception | None = None
    attempt = 0
    while attempt < attempts:
        try:
            async with limiter():  # one shared budget of in-flight requests
                resp = await client().post(url, json=body, headers=headers)
        except httpx.HTTPError as e:  # network hiccup: retry like a 5xx
            last_error = LLMError(f"LLM request failed: {e}")
            if attempt < attempts - 1:
                await asyncio.sleep(_retry_delay(None, attempt))
                attempt += 1
                continue
            raise last_error from e

        if resp.status_code == 400 and _has_structured_output(body):
            # Proxy may not support structured outputs: keep the schema in the
            # prompt so the model still knows what to produce.
            _drop_structured_output(body, _schema_prompt(system, schema))
            last_error = LLMError(f"LLM 400: {resp.text[:300]}")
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
                        "LLM 429 (лимит одновременных запросов): повтор %d/%d через %.1fс",
                        attempt + 1, attempts - 1, delay,
                    )
                last_error = LLMError(f"LLM {resp.status_code}: {resp.text[:300]}")
                await asyncio.sleep(delay)
                attempt += 1
                continue

        if resp.status_code >= 400:
            raise LLMError(f"LLM {resp.status_code}: {resp.text[:300]}")

        try:
            data = resp.json()
            # Spent tokens count even when the answer turns out unusable.
            usage.record(body["model"], data.get("usage"))
            return _parse_json(_output_text(data))
        except (json.JSONDecodeError, LLMError) as e:
            last_error = e
            if attempt < attempts - 1:
                await asyncio.sleep(_retry_delay(None, attempt))
                attempt += 1
                continue
            raise

        attempt += 1

    raise last_error or LLMError("LLM: no usable response")
