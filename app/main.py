"""FastAPI application factory."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import scans, system
from app.config import Settings, get_settings
from app.database import session
from app.services.scan_service import ScanService

BASE = Path(__file__).resolve().parent
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app(settings: Settings | None = None, ai_provider=None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        session.configure(settings.database_url)
        app.state.scans.mark_interrupted()
        yield
        await app.state.scans.wait_all()

    app = FastAPI(title="WebSignal Intelligence", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.scans = ScanService(settings, ai_provider=ai_provider)
    app.include_router(scans.router)
    app.include_router(system.router)
    app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(BASE / "templates" / "index.html", headers={"Cache-Control": "no-store"})

    return app


app = create_app()
