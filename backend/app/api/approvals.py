"""Approvals API endpoints — list and act on pending human approvals."""

import logging
from typing import List, Optional
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel

from app.database.connection import get_db
from app.models.approval import Approval
from app.models.finding import Finding
from app.models.workflow import Workflow
from app.core.security import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/approvals", tags=["Approvals"])


class ApprovalActionRequest(BaseModel):
    action: str  # "APPROVED", "REJECTED", "NEEDS_REVISION"
    reviewer_notes: Optional[str] = None


class ApprovalResponse(BaseModel):
    id: str
    finding_id: str
    status: str
    reviewer_notes: str | None
    
    model_config = {"from_attributes": True}


@router.get("/pending", response_model=List[ApprovalResponse])
async def api_get_pending_approvals(
    user_id: str = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """List all pending approvals for the current user's workflows."""
    result = await db.execute(
        select(Approval)
        .join(Finding, Approval.finding_id == Finding.id)
        .join(Workflow, Finding.workflow_id == Workflow.id)
        .where(Approval.status == "PENDING", Workflow.user_id == user_id)
    )
    approvals = result.scalars().all()
    
    return [ApprovalResponse.model_validate(a) for a in approvals]


@router.post("/{approval_id}/action", response_model=ApprovalResponse)
async def api_action_approval(
    approval_id: str,
    request: ApprovalActionRequest,
    user_id: str = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Approve, reject, or request revision for a finding."""
    
    if request.action not in ["APPROVED", "REJECTED", "NEEDS_REVISION"]:
        raise HTTPException(status_code=400, detail="Invalid action")
        
    from sqlalchemy.orm import joinedload
    result = await db.execute(select(Approval).options(joinedload(Approval.finding)).where(Approval.id == approval_id))
    approval = result.scalar_one_or_none()
    
    if not approval:
        raise HTTPException(status_code=404, detail="Approval not found")

    workflow_res = await db.execute(select(Workflow).where(Workflow.id == approval.finding.workflow_id).with_for_update())
    workflow = workflow_res.scalar_one_or_none()
    if not workflow or workflow.user_id != user_id:
        raise HTTPException(status_code=403, detail="Unauthorized access to approval")
        
    # Serialize decisions on the workflow, including automatic resumption.
    from sqlalchemy import update
    if approval.status in ("APPROVED", "REJECTED", "NEEDS_REVISION"):
        raise HTTPException(400, "Approval has already been decided.")
    if workflow.status != "awaiting_approval":
        raise HTTPException(400, "This workflow is no longer awaiting review.")
    saved = await db.execute(
        update(Approval).where(Approval.id == approval.id, Approval.status == "PENDING")
        .values(status=request.action, reviewer_id=user_id, reviewer_notes=request.reviewer_notes,
                workflow_id=workflow.id, decided_at=datetime.now(timezone.utc))
    )
    if saved.rowcount != 1:
        raise HTTPException(400, "This finding has already been reviewed.")
    await db.refresh(approval)
    response = ApprovalResponse.model_validate(approval)
    workflow_id = workflow.id
    await db.commit()
    # A saved decision survives a failed generator. Resume can be retried safely.
    from app.api.workflows import finish_review
    await finish_review(db, workflow_id, user_id, automatic=True)
    return response
