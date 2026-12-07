"""Application entry point: lifespan, middleware, routers and the SPA."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import chapters, detector, llm, mangadex, pipeline, prefs, store
from .api import projects, titles
from .api import settings as settings_api
from .api.deps import install_error_handlers
from .config import settings

# Our own loggers (chapters, pipeline, detector) must reach the console the
# server runs in: uvicorn only configures its own ones, the root stays silent.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logging.getLogger().setLevel(logging.INFO)
# Keep the console readable: one line per page beats a flood of HTTP traces.
for _noisy in ("httpx", "httpcore", "PIL", "huggingface_hub", "urllib3"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.ensure_dirs()
    store.bus.bind_loop(asyncio.get_running_loop())
    for p in store.list_all():  # nothing survives a restart
        if p.running:
            p.running = False
            store.save(p)
    await asyncio.to_thread(detector._session)  # warm up the model
    try:
        yield
    finally:
        for pid in list(pipeline._tasks):
            await pipeline.stop(pid)
        await chapters.shutdown_pdf()
        await llm.aclose()
        await mangadex.aclose()


app = FastAPI(title="MangaTranslate", lifespan=lifespan)
install_error_handlers(app)

if settings.cors_origins:
    # The SPA is served from this same origin and needs no CORS. Allow only
    # what is listed explicitly (e.g. a Vite dev server on another port).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "llm_configured": bool(settings.llm_api_key),
        "llm_api": settings.llm_api,
        "model": prefs.model(),
    }


app.include_router(projects.router)
app.include_router(titles.router)
app.include_router(settings_api.router)


# ── Frontend (no build step: served as is) ───────────────────────────────

DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


class NoCacheStatic(StaticFiles):
    """The SPA is served without a build step: never let the browser keep an
    old app.js after the server is restarted with new code."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        # "/" arrives as path "." and is answered with index.html: go by the
        # content type, not by the requested name.
        content_type = response.headers.get("content-type", "")
        if content_type.startswith(("text/html", "text/javascript", "application/javascript", "text/css")):
            response.headers["Cache-Control"] = "no-store"
        return response


if DIST.exists():
    app.mount("/", NoCacheStatic(directory=DIST, html=True), name="frontend")
