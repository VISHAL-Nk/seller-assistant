"""FastAPI application for the Deligo seller assistant."""
from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from typing import Any, Optional

import anthropic
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from . import __version__
from . import db as dbmod
from .api import admin, ask, listings
from .catalog import Catalog
from .config import Settings, get_settings
from .service import SellerAssistant
from .store import SuggestionStore


def _setup_logging(level: str) -> None:
    logger.remove()
    logger.add(sys.stdout, level=level,
               format="<green>{time:HH:mm:ss}</green> | <level>{level: <7}</level> | {name}:{line} - {message}")


def create_app(settings: Optional[Settings] = None, *, db: Any = None,
               anthropic_client: Any = None) -> FastAPI:
    settings = settings or get_settings()
    _setup_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        st = app.state
        st.settings = settings
        st.db = db if db is not None else dbmod.connect(settings.mongodb_uri, settings.mongodb_db_name)
        st.store = SuggestionStore(st.db, settings)
        try:
            await st.store.ensure_indexes()
        except Exception as exc:  # noqa: BLE001 - Mongo may come up later
            logger.warning("Could not create indexes yet: {}", exc)
        st.anthropic_configured = bool(settings.anthropic_api_key) or anthropic_client is not None
        st.anthropic = anthropic_client or anthropic.AsyncAnthropic(
            api_key=settings.anthropic_api_key or None)
        if not st.anthropic_configured:
            logger.warning("ANTHROPIC_API_KEY is not set: drafts and questions will return 503")
        if not settings.seller_assistant_jwt_secret:
            logger.warning("SELLER_ASSISTANT_JWT_SECRET is not set: every request will be rejected")
        st.catalog = Catalog(st.db, settings)
        st.assistant = SellerAssistant(db=st.db, settings=settings, client=st.anthropic,
                                       catalog=st.catalog, store=st.store)
        yield
        if db is None:
            dbmod.close()

    app = FastAPI(title="Deligo Seller Assistant", version=__version__, lifespan=lifespan,
                  docs_url="/docs" if settings.debug else None, redoc_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=False,  # Auth is a bearer token, not cookies
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )
    for r in (listings.router, ask.router, admin.router):
        app.include_router(r)

    @app.get("/health", tags=["system"])
    async def health():
        return {"status": "ok", "service": "deligo-seller-assistant", "version": __version__}

    @app.get("/healthz", tags=["system"])
    async def healthz(request: Request):
        st = request.app.state
        mongo_ok = True
        try:
            await st.db.command("ping")
        except Exception:  # noqa: BLE001
            mongo_ok = False
        checks = {"mongo": mongo_ok, "anthropic_key": st.anthropic_configured,
                  "token_secret": bool(st.settings.seller_assistant_jwt_secret)}
        ok = all(checks.values())
        return JSONResponse({"ready": ok, "version": __version__, "checks": checks},
                            status_code=200 if ok else 503)

    return app


app = create_app()
