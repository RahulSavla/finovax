"""Document management API — upload, list, detail, delete, processing status."""

from pathlib import Path
import uuid
import logging

from sqlalchemy.orm import noload
from fastapi import Request, Response, APIRouter, Depends, HTTPException, UploadFile, File, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from fastapi.security import HTTPAuthorizationCredentials

from app.core.config import settings
from app.database.connection import get_db
from app.core.security import decode_access_token, security_scheme
from app.models.document import Document, DocumentChunk, DocumentStatus
from app.schemas.documents import DocumentResponse, DocumentListResponse
from app.ingestion.validators import (
    validate_file_extension, validate_file_size,
    validate_file_content_bytes, sanitize_filename,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/documents", tags=["Documents"])


def _get_user_id(credentials: HTTPAuthorizationCredentials) -> str:
    payload = decode_access_token(credentials.credentials)
    return payload["sub"]


@router.post("/upload", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request, response: Response,
    file: UploadFile = File(...),
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db),
):
    """Upload a financial document for processing.

    Supported formats: PDF, DOCX, XLSX, CSV, TXT.
    The document will be parsed, chunked, embedded, and stored.
    """
    user_id = _get_user_id(credentials)

    # Validate
    original_filename = sanitize_filename(file.filename or "unknown")
    extension = validate_file_extension(original_filename)

    content = await file.read(settings.max_upload_size_bytes + 1)
    file_size = len(content)
    validate_file_size(file_size)
    validate_file_content_bytes(content, extension)

    # Lazy import heavy parsers/embeddings/ChromaDB so FastAPI binds port fast on boot
    from app.ingestion.processor import save_upload_file, process_document

    # Create document record
    document_id = str(uuid.uuid4())
    stored_filename = f"{document_id}.{extension}"

    queued = settings.cloud and extension == "pdf"
    file_path = (f"postgres/{stored_filename}" if queued else
                 await save_upload_file(content, stored_filename, document_id))

    document = Document(
        id=document_id,
        owner_id=user_id,
        filename=stored_filename,
        original_filename=original_filename,
        document_type=extension,
        file_size=file_size,
        file_path=file_path,
        status=DocumentStatus.PENDING,
    )
    try:
        db.add(document)
        if settings.cloud:
            from app.database.cloud import store_file
            await store_file(db, document_id, content)
        del content
        await db.commit()
        await db.refresh(document)
    except Exception:
        if settings.cloud and not queued:
            Path(file_path).unlink(missing_ok=True)
        raise

    if queued:
        request.app.state.pdf_wake.set()
        response.status_code = status.HTTP_202_ACCEPTED
        return DocumentResponse.model_validate(document)

    try:
        document = await process_document(document_id, file_path, extension, db)
    except Exception as e:
        logger.error(f"Processing failed for {document_id}: {e}", exc_info=True)
        try:
            document.status = DocumentStatus.FAILED
            document.error_message = "Upload processing failed" if settings.cloud else str(e)[:500]
            await db.commit()
        except Exception:
            pass

    finally:
        if settings.cloud:
            Path(file_path).unlink(missing_ok=True)

    return DocumentResponse.model_validate(document)


@router.get("/", response_model=DocumentListResponse)
async def list_documents(
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db),
):
    """List all documents uploaded by the current user."""
    user_id = _get_user_id(credentials)

    result = await db.execute(
        select(Document).options(noload(Document.chunks))
        .where(Document.owner_id == user_id)
        .order_by(Document.created_at.desc())
    )
    documents = result.scalars().all()

    return DocumentListResponse(
        documents=[DocumentResponse.model_validate(d) for d in documents],
        total=len(documents),
    )


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: str,
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db),
):
    """Get details of a specific document."""
    user_id = _get_user_id(credentials)

    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.owner_id == user_id,
        )
    )
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    return DocumentResponse.model_validate(document)


@router.post("/{document_id}/retry", response_model=DocumentResponse, status_code=202)
async def retry_pdf(
    document_id: str, request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db),
):
    if not settings.cloud:
        raise HTTPException(404, "Only available for hosted PDFs.")
    document = await db.scalar(select(Document).options(noload(Document.chunks)).where(
        Document.id == document_id, Document.owner_id == _get_user_id(credentials),
        Document.document_type == "pdf",
    ).with_for_update())
    if document is None:
        raise HTTPException(404, "PDF not found")
    if document.status != DocumentStatus.FAILED:
        raise HTTPException(409, "Only failed PDFs can be retried.")
    document.status = DocumentStatus.PENDING
    document.error_message = None
    document.total_chunks = 0
    await db.commit()
    request.app.state.pdf_wake.set()
    return DocumentResponse.model_validate(document)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: str,
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db),
):
    """Delete a document and its associated chunks from ChromaDB and PostgreSQL."""
    user_id = _get_user_id(credentials)

    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.owner_id == user_id,
        )
    )
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(status_code=404, detail="Document not found")

    if settings.cloud and document.status in (DocumentStatus.PENDING, DocumentStatus.PROCESSING):
        raise HTTPException(409, "Wait for processing to finish before deleting.")

    # Delete from ChromaDB
    try:
        from app.rag.vector_store import delete_document_chunks
        if not settings.cloud:
            delete_document_chunks(document_id)
    except Exception as e:
        logger.warning(f"Failed to delete ChromaDB chunks for {document_id}: {e}")
        raise HTTPException(503, "Index unavailable. Retry deletion later.") from e

    from app.ingestion.processor import UPLOAD_DIR
    from app.models.financial_data import FinancialDataRecord
    from sqlalchemy import delete
    await db.execute(delete(FinancialDataRecord).where(FinancialDataRecord.document_id == document.id))
    saved = UPLOAD_DIR / document.id / document.filename
    if saved.resolve().parent == (UPLOAD_DIR / document.id).resolve() and saved.resolve().is_relative_to(UPLOAD_DIR.resolve()):
        saved.unlink(missing_ok=True)

    # Delete from database (cascade deletes chunks)
    await db.delete(document)
    await db.commit()


