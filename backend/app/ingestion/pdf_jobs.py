"""One cloud PDF job at a time, with PostgreSQL as the durable queue."""
import asyncio
from contextlib import asynccontextmanager, suppress
import logging
import os
from pathlib import Path

import psycopg
from sqlalchemy import select, update
from sqlalchemy.orm import noload

from app.database.connection import async_session_factory
from app.database.cloud import load_file
from app.models.document import Document, DocumentStatus as Status

log = logging.getLogger(__name__)


async def _drain():
    # A rolling deploy can briefly run both revisions. The direct Neon session
    # releases its advisory lock even if the old process exits unexpectedly.
    async with await psycopg.AsyncConnection.connect(
        os.environ["DATABASE_URL"], autocommit=True, connect_timeout=12
    ) as lock:
        await lock.execute("SELECT pg_advisory_lock(621501, 1)")
        async with async_session_factory() as db:
            await db.execute(update(Document).where(
                Document.document_type == "pdf", Document.status == Status.PROCESSING,
            ).values(status=Status.FAILED, error_message="Processing was interrupted. Retry this PDF."))
            await db.commit()

        while True:
            async with async_session_factory() as db:
                doc = await db.scalar(select(Document).options(noload(Document.chunks)).where(
                    Document.document_type == "pdf", Document.status == Status.PENDING,
                ).order_by(Document.created_at).limit(1).with_for_update())
                if doc is None:
                    return
                doc_id = doc.id
                doc.status = Status.PROCESSING
                await db.commit()
            try:
                await asyncio.wait_for(_process(doc_id), timeout=300)
            except Exception:
                log.exception("PDF job %s failed", doc_id)
                async with async_session_factory() as db:
                    await db.execute(update(Document).where(
                        Document.id == doc_id, Document.status == Status.PROCESSING
                    ).values(status=Status.FAILED, error_message="Processing stopped. Retry or split the PDF."))
                    await db.commit()


async def _process(doc_id):
    from app.ingestion.processor import save_upload_file, process_document
    async with async_session_factory() as db:
        content = await load_file(db, doc_id)
        if not content:
            raise ValueError("Original file missing")
        await db.commit()
        path = await save_upload_file(content, f"{doc_id}.pdf", doc_id)
        del content
        try:
            await process_document(doc_id, path, "pdf", db)
        finally:
            Path(path).unlink(missing_ok=True)


async def _run(wake):
    while True:
        await wake.wait()
        wake.clear()
        try:
            await _drain()
        except Exception:
            log.exception("PDF queue unavailable, retrying")
            await asyncio.sleep(15)
            wake.set()


@asynccontextmanager
async def pdf_queue(app):
    wake = app.state.pdf_wake = asyncio.Event()
    wake.set()  # Recover queued work and surface interrupted jobs after restart.
    worker = asyncio.create_task(_run(wake))
    try:
        yield
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
