"""PostgreSQL storage for the cloud demo. No application state depends on Render's disk."""
from contextlib import asynccontextmanager
import json
import os

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import text

from app.core.config import settings
from app.workflows import checkpointer


@asynccontextmanager
async def cloud_storage(engine):
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS document_files (
                document_id varchar(36) PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
                content bytea NOT NULL
            )
        """))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS chunk_vectors (
                chunk_id varchar(36) PRIMARY KEY REFERENCES document_chunks(id) ON DELETE CASCADE,
                embedding vector(384) NOT NULL
            )
        """))

    async with AsyncConnectionPool(
        os.environ["DATABASE_URL"], min_size=0, max_size=2, open=False,
        check=AsyncConnectionPool.check_connection,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None},
    ) as pool:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        checkpointer.cloud_saver = saver
        try:
            yield
        finally:
            checkpointer.cloud_saver = None


async def store_file(db, document_id, content):
    await db.flush()
    await db.execute(text("""
        INSERT INTO document_files(document_id, content) VALUES (:doc, :content)
    """), {"doc": document_id, "content": content})


async def load_file(db, document_id):
    return await db.scalar(text("""
        SELECT content FROM document_files WHERE document_id = :doc
    """), {"doc": document_id})


async def store_vectors(db, chunks, embeddings):
    await db.flush()
    await db.execute(text("""
        INSERT INTO chunk_vectors(chunk_id, embedding) VALUES (:id, CAST(:vec AS vector))
    """), [{"id": chunk.id, "vec": json.dumps(vector, allow_nan=False)}
           for chunk, vector in zip(chunks, embeddings, strict=True)])


def search(owner_id, document_ids, embedding, limit):
    """Search only this user's completed documents, returning the existing citation format."""
    if not owner_id:
        raise ValueError("Missing document owner")
    statement = """
        SELECT c.chromadb_id, c.content, c.document_id, c.page_number, c.sheet_name,
               c.row_range, d.original_filename, d.document_type,
               v.embedding <=> %s::vector AS distance
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        JOIN chunk_vectors v ON v.chunk_id = c.id
        WHERE d.owner_id = %s AND d.status = 'COMPLETED' AND c.embedding_model = %s
    """
    params = [json.dumps(embedding, allow_nan=False), owner_id, settings.embedding_model]
    if document_ids:
        statement += " AND c.document_id = ANY(%s::varchar[])"
        params.append(document_ids)
    statement += " ORDER BY distance, c.id LIMIT %s"
    params.append(limit)
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=10) as conn:
        rows = conn.execute(statement, params).fetchall()
    return {
        "ids": [[r["chromadb_id"] for r in rows]],
        "documents": [[r["content"] for r in rows]],
        "distances": [[r["distance"] for r in rows]],
        "metadatas": [[{
            "document_id": r["document_id"], "document_name": r["original_filename"],
            "document_type": r["document_type"], "page_number": r["page_number"] or 0,
            "sheet_name": r["sheet_name"], "row_range": r["row_range"],
        } for r in rows]],
    }
