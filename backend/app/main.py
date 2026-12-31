"""FinovaX FastAPI application entry point.

Configures CORS, registers routers, and manages application lifecycle.
"""

import os
from pathlib import Path
import sys
if sys.platform == "win32" and os.getenv("FINOVAX_CLOUD", "").lower() != "true":
    import torch  # noqa: F401 — Must precede C-extensions like PyMuPDF on Windows
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.database.connection import engine
from app.database.base import Base
from app.models import *  # noqa: F401, F403 — ensures all models are registered
from app.observability import setup_logging

# Configure structlog globally
setup_logging(settings.log_level)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifecycle — create tables on startup, cleanup on shutdown."""
    logger.info(f"Starting {settings.app_name} v{settings.app_version}")

    if os.getenv("FINOVAX_ENV") == "production":
        if settings.debug or len(settings.jwt_secret_key) < 32:
            raise RuntimeError("Set DEBUG=false and supply a private JWT_SECRET_KEY of at least 32 characters.")
    if settings.cloud:
        if len(os.getenv("REGISTRATION_CODE", "")) < 16:
            raise RuntimeError("Set a private REGISTRATION_CODE of at least 16 characters.")
        if os.getenv("EMBEDDING_PROVIDER") != "google" or settings.google_api_key in ("", "test_key"):
            raise RuntimeError("Cloud search requires Google embeddings and GOOGLE_API_KEY.")
    # Create database tables
    from sqlalchemy import text
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        from sqlalchemy import inspect
        columns = await conn.run_sync(lambda c: {x["name"] for x in inspect(c).get_columns("approvals")})
        for col_name, col_sql in [
            ("workflow_id", "VARCHAR(36)"),
            ("reviewer_id", "VARCHAR(36)"),
        ]:
            if col_name not in columns:
                await conn.execute(text(f"ALTER TABLE approvals ADD COLUMN {col_name} {col_sql}"))
    logger.info("Database tables created/verified.")

    try:
        if settings.cloud:
            from app.database.cloud import cloud_storage
            from app.ingestion.pdf_jobs import pdf_queue
            async with cloud_storage(engine), pdf_queue(app):
                yield
        else:
            yield
    finally:
        await engine.dispose()
    logger.info("Application shutdown complete.")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Evidence-grounded autonomous multi-agent financial intelligence platform",
    lifespan=lifespan,
)

# Same-origin deployments require no CORS exceptions.
_allow_origins = settings.cors_origins_list
if "*" in _allow_origins and os.getenv("FINOVAX_ENV") == "production":
    raise RuntimeError("Use explicit CORS_ORIGINS in production")

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers
from app.api.auth import router as auth_router
from app.api.documents import router as documents_router
from app.api.chat import router as chat_router
from app.api.workflows import router as workflows_router
from app.api.approvals import router as approvals_router
from app.api.reports import router as reports_router
from app.api.analytics import router as analytics_router

app.include_router(auth_router)
app.include_router(documents_router)
app.include_router(chat_router)
app.include_router(workflows_router)
app.include_router(approvals_router)
app.include_router(reports_router)
app.include_router(analytics_router)


@app.get("/api/health")
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "pdf_queue": settings.cloud,
        "openrouter_fallback": settings.router_backup_enabled,
        "gemini_fallback": bool(settings.gemini_fallback and settings.active_provider == "openrouter" and settings.google_api_key not in ("", "test_key") and settings.llm_model),
        "provider": settings.active_provider,
        "model": settings.active_model if settings.model_configured else None,
        "model_configured": settings.model_configured,
        "app": settings.app_name,
        "version": settings.app_version,
    }

# Optional single-origin deployment. Never return the React shell for unknown APIs.
_ui = Path(os.getenv("FINOVAX_UI", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
if (_ui / "index.html").is_file():
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    app.mount("/assets", StaticFiles(directory=_ui / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str):
        if path == "favicon.svg":
            return FileResponse(_ui / "favicon.svg")
        if path.split("/", 1)[0] not in {
            "", "login", "register", "forgot-password", "reset-password", "overview",
            "dashboard", "documents", "chat", "workflows", "approvals", "reports", "settings",
        }:
            raise HTTPException(404, "Not found")
        return FileResponse(_ui / "index.html", headers={"Cache-Control": "no-cache"})
