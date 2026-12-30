"""Explicit database selection. Local runs use SQLite by default."""

import os
import logging
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.core.config import settings

logger = logging.getLogger(__name__)

_db_url = os.getenv("DATABASE_URL") or settings.sqlite_url
if settings.cloud:
    if not _db_url.startswith("postgresql://"):
        raise RuntimeError("Set DATABASE_URL to a direct PostgreSQL connection URI.")
    _db_url = _db_url.replace("postgresql://", "postgresql+psycopg://", 1)
elif _db_url.startswith(("postgres://", "postgresql://")):
    _db_url = "postgresql+asyncpg://" + _db_url.split("://", 1)[1]

connect_args = {}
if "sqlite" in _db_url:
    connect_args = {
        "check_same_thread": False,
        "timeout": 60,
    }

engine = create_async_engine(
    _db_url,
    echo=False,
    pool_pre_ping=True,
    hide_parameters=settings.cloud,
    connect_args=connect_args,
)

if "sqlite" in _db_url:
    from sqlalchemy import event

    @event.listens_for(engine.sync_engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=60000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncSession:
    """FastAPI dependency that yields an async database session."""
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
