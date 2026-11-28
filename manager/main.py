"""olah-cache-manager: list/delete olah cache entries and pre-fill the cache.

Run with ``uvicorn manager.main:app``.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .api import router
from .config import Settings
from .jobs import DownloadManager, Store
from .olah_client import OlahClient

logging.basicConfig(level=os.environ.get("MANAGER_LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        client = OlahClient(settings.olah_url, settings.hf_token, settings.stall_timeout)
        store = Store(settings.state_path)
        manager = DownloadManager(settings, client, store)
        app.state.settings = settings
        app.state.manager = manager
        await manager.start()
        try:
            yield
        finally:
            await manager.stop()
            await client.aclose()
            store.close()

    app = FastAPI(title="olah cache manager", lifespan=lifespan,
                  docs_url=None, redoc_url=None,
                  openapi_url="/api/openapi.json" if os.environ.get("MANAGER_DEV") else None)
    app.include_router(router)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "repos_path": settings.repos_path,
                "delete_enabled": settings.delete_enabled, "olah_url": settings.olah_url}

    if os.path.isdir(settings.static_dir):
        app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="ui")
    else:
        @app.get("/", response_class=HTMLResponse)
        def no_ui():
            return ("<p>Frontend not built. Run <code>pnpm -C frontend build</code> "
                    "or use the dev server (<code>pnpm -C frontend dev</code>).</p>")

    return app


app = create_app()
