"""Chat API — conversational query with RAG retrieval and citations."""

import asyncio
import uuid
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from fastapi.security import HTTPAuthorizationCredentials

from app.database.connection import get_db
from app.core.security import decode_access_token, security_scheme
from app.core.llm_service import generate_answer
from app.core.config import settings
from app.services.statement_chat import statement_answer
from app.models.conversation import Conversation, Message
from app.models.document import Document
from app.schemas.documents import ChatRequest, ChatResponse, Citation
from app.rag.retriever import retrieve_evidence, format_evidence_for_llm

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["Chat"])


@router.post("/query", response_model=ChatResponse)
async def chat_query(
    request: ChatRequest,
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db),
):
    """Process a conversational query with RAG retrieval.

    1. Retrieve relevant evidence from ChromaDB
    2. Generate a grounded answer using the LLM
    3. Return answer with real citations
    """
    payload = decode_access_token(credentials.credentials)
    user_id = payload["sub"]

    # Get or create conversation
    conversation_id = request.conversation_id
    if conversation_id:
        result = await db.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
        )
        conversation = result.scalar_one_or_none()
        if not conversation:
            raise HTTPException(status_code=404, detail="Conversation not found")
    else:
        conversation = Conversation(
            id=str(uuid.uuid4()),
            user_id=user_id,
            title=request.query[:100],
        )
        db.add(conversation)
        await db.flush()

    # Validate document_ids belong to user if specified
    document_ids = request.document_ids
    if document_ids:
        result = await db.execute(
            select(Document.id).where(
                Document.id.in_(document_ids),
                Document.owner_id == user_id,
            )
        )
        valid_ids = [row[0] for row in result.all()]
        if len(valid_ids) != len(document_ids):
            raise HTTPException(status_code=400, detail="Some document IDs are invalid or not owned by you")
        document_ids = valid_ids

    # Use only prior questions from this authorized thread to resolve follow-ups.
    # Earlier model output must never become source evidence.
    context_query = request.query
    if conversation_id:
        previous = await db.execute(
            select(Message.content).where(Message.conversation_id == conversation.id,
                                          Message.role == "user")
            .order_by(Message.created_at.desc()).limit(2)
        )
        context = " | ".join(q[:300] for q in reversed(previous.scalars().all()))
        if context:
            context_query = f"Previous questions: {context}\nCurrent question: {request.query}"

    # Save user message
    user_message = Message(
        id=str(uuid.uuid4()),
        conversation_id=conversation.id,
        role="user",
        content=request.query,
    )
    db.add(user_message)

    # 1. Retrieve evidence — pass owner_id so ChromaDB is always filtered by tenant.
    workflow_summary = []
    try:
        retrieval_result = await asyncio.to_thread(retrieve_evidence,
            query=context_query,
            owner_id=user_id,
            document_ids=document_ids,
        )
        workflow_summary.append(retrieval_result.workflow_summary)
    except Exception as e:
        logger.error(f"Retrieval failed: {e}", exc_info=True)
        raise HTTPException(503, "Evidence retrieval unavailable. Check the embedding quota and retry.") from e

    citations = retrieval_result.citations
    agents = ["Document Retrieval Agent"]
    configured = settings.model_configured
    answer = None
    if configured and citations:
        try:
            answer = await generate_answer(
                query=context_query, evidence_context=format_evidence_for_llm(citations),
            )
            workflow_summary.append("Generated interpretation from retrieved passages")
        except Exception:
            logger.warning("Model unavailable. Checking statement rows locally.")

    if not answer and citations:
        local = await statement_answer(db, user_id, document_ids, request.query, citations)
        if local:
            answer, citations = local
            agents.append("Financial Analysis Agent")
            workflow_summary.append("Calculated locally from matched statement rows")
        else:
            answer = (
                "I found related passages but could not verify a direct answer from the statement rows. "
                "Select one document and ask for a figure or ratio, such as total revenue or debt-to-equity. "
                "You can also expand the sources below."
            )
            workflow_summary.append("Source passages only")
    if not answer:
        answer = "No matching passages found. Check the selected document and its indexing status."
        workflow_summary.append("No evidence found")

    # Save assistant message
    assistant_message = Message(
        id=str(uuid.uuid4()),
        conversation_id=conversation.id,
        role="assistant",
        content=answer,
        citations=[c.model_dump() for c in citations] if citations else None,
        agents_involved=agents,
        confidence=None,  # Will be added in M3 with groundedness
    )
    db.add(assistant_message)
    await db.flush()

    return ChatResponse(
        answer=answer,
        citations=citations,
        conversation_id=conversation.id,
        message_id=assistant_message.id,
        agents_involved=agents,
        workflow_summary=workflow_summary,
    )


@router.get("/conversations")
async def list_conversations(
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db),
):
    """List all conversations for the current user."""
    payload = decode_access_token(credentials.credentials)
    user_id = payload["sub"]

    result = await db.execute(
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.updated_at.desc())
    )
    conversations = result.scalars().all()

    return {
        "conversations": [
            {
                "id": c.id,
                "title": c.title,
                "created_at": c.created_at.isoformat() if c.created_at else None,
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            }
            for c in conversations
        ]
    }


@router.get("/conversations/{conversation_id}/messages")
async def get_conversation_messages(
    conversation_id: str,
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
    db: AsyncSession = Depends(get_db),
):
    """Get all messages in a conversation."""
    payload = decode_access_token(credentials.credentials)
    user_id = payload["sub"]

    result = await db.execute(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    )
    conversation = result.scalar_one_or_none()
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")

    return {
        "conversation_id": conversation.id,
        "title": conversation.title,
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "citations": m.citations,
                "agents_involved": m.agents_involved,
                "confidence": m.confidence,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in conversation.messages
        ],
    }
