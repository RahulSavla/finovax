"""Workflows API endpoints — execute and track LangGraph workflows."""

import logging
import re
from datetime import datetime
from typing import List, Dict, Any, Optional

from fastapi.encoders import jsonable_encoder
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel

from app.database.connection import get_db
from app.models.document import Document
from app.models.financial_data import FinancialDataRecord
from app.models.workflow import Workflow, WorkflowStep
from app.core.security import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/workflows", tags=["Workflows"])


def normalize_entity_name(name):
    """Compare display aliases without accepting arbitrary substrings."""
    words = re.sub(r"[\W_]+", " ", name or "").casefold().split()
    while words and words[-1] in {
        "limited", "ltd", "inc", "corporation", "corporate", "corp", "llc", "plc",
        "technologies", "company", "financial", "statements", "governance", "policy",
        "compliance", "covenant", "and", "review", "management", "copy", "synthetic",
        "test", "finovax", "style", "results", "master", "intelligence", "dataset",
        "notes", "service", "lines", "schedule", "operating", "analysis", "transaction",
    }:
        words.pop()
    normalized = " ".join(words)
    if normalized in ("unknown entity", "unknown"):
        return ""
    return {"alphabet": "google", "tata consultancy services": "tcs"}.get(normalized, normalized)


def selected_sources(documents, requested=""):
    from app.models.document import DocumentStatus
    if any(d.status != DocumentStatus.COMPLETED for d in documents):
        raise HTTPException(400, "Wait for every selected document to finish processing.")
    names = {normalize_entity_name(d.entity_name) for d in documents}
    names.discard("")
    requested_key = normalize_entity_name(requested)
    if len(names) > 1 or (names and requested_key and requested_key not in names):
        raise HTTPException(400, "Choose one company. The selected files and entity must match.")
    currencies = set()
    for d in documents:
        head = " ".join(c.content for c in sorted(d.chunks, key=lambda c: c.chunk_index)[:8])
        # Annual reports can specify the currency in prose rather than a column header.
        if d.document_type in {"txt", "pdf", "docx"}:
            amounts = set(re.findall(r"\b(USD|INR|EUR|GBP)\s+[\d,]+", head.upper()))
            if len(amounts) == 1:
                currencies.update(amounts)
        for code in ("USD", "INR", "EUR", "GBP"):
            if re.search(rf"(?i)(?:amount_|currency\s*[:=|]?\s*|\|\s*){code}(?:_|$|[,;]|\s*\||\s+\d|\s*$)", head):
                currencies.add(code)
    if len(currencies) > 1:
        raise HTTPException(400, "Different reporting currencies selected. Run separate workflows.")
    return requested.strip() or min((d.entity_name for d in documents if normalize_entity_name(d.entity_name)),
                                    key=len, default="Unknown Entity")


def checked_values(documents, records):
    """Block contradictory structured statements instead of blending company datasets."""
    from app.agents.financial_analysis import FinancialAnalysisAgent
    docs = {d.id: d for d in documents}
    seen = {}
    for row in records:
        if row.value is None or docs[row.document_id].document_type not in {"csv", "xlsx"}:
            continue
        value = abs(row.value) if row.field_name in {
            "capital_expenditure", "interest_expense", "operating_expenses", "cost_of_goods_sold"
        } else row.value
        previous = seen.get(row.field_name)
        if previous and previous[0] != value:
            raise HTTPException(400, f"Conflicting {row.field_name} for {row.period_label} in "
                                f"{previous[1]} and {docs[row.document_id].original_filename}. "
                                "Select one consistent set of financial statements.")
        seen[row.field_name] = value, docs[row.document_id].original_filename
    return FinancialAnalysisAgent()._records_to_dict(records)


def source_evidence(documents, records, period):
    """Retain statement provenance even if semantic search ranks a different passage first."""
    from collections import defaultdict
    from app.agents.financial_analysis import FinancialAnalysisAgent
    agent = FinancialAnalysisAgent()
    agent._records_to_dict(records)
    grouped = defaultdict(list)
    for field, row in getattr(agent, "source_records", {}).items():
        grouped[row.document_id].append(f"{row.source_sheet or ''} {row.source_row} = {row.value:,f}".strip())
    sources = []
    for d in documents:
        base = dict(document_id=d.id, document_name=d.original_filename, document_type=d.document_type)
        if grouped[d.id]:
            sources.append(dict(base, source_kind="statement", passage_text=period+" — "+" | ".join(grouped[d.id])))
        if d.document_type in {"pdf", "txt", "docx"}:
            # Keep policy and contextual passages available independent of vector search.
            for c in sorted(d.chunks, key=lambda ch: ch.chunk_index):
                if re.search(r"(?i)C-\d{3}|covenant|authori[sz]ation|customer concentration|litigation|potential damages|fiscal year ended|effective date", c.content):
                    sources.append(dict(base, chunk_id=c.id, page_number=c.page_number, passage_text=c.content,
                                        source_kind="policy" if re.search("(?i)policy|covenant",d.original_filename) else "context"))
                    if sum(1 for e in sources if e["document_id"] == d.id) >= 12:
                        break
    return sorted(sources, key=lambda e: e["source_kind"] != "statement")


class WorkflowStartRequest(BaseModel):
    progress_id: str | None = None
    query: str
    entity_name: str
    period_labels: List[str]
    document_ids: List[str]


class FindingOut(BaseModel):
    id: str
    title: str
    description: str
    severity: str
    citations: List[str] = []


class DocumentOut(BaseModel):
    id: str
    original_filename: str


class ExecutionLogEntry(BaseModel):
    timestamp: str
    agent: str
    message: str


class WorkflowResponse(BaseModel):
    id: str
    status: str
    query: str
    entity_name: str | None = None
    steps_completed: List[str]
    report_html: str | None = None
    report_ready: bool = False
    state_data: dict | None = None
    created_at: str | None = None
    findings: List[FindingOut] = []
    documents: List[DocumentOut] = []
    execution_log: List[ExecutionLogEntry] = []

    model_config = {"from_attributes": True}


class WorkflowPreviewResponse(BaseModel):
    entity_name: str
    periods: Dict[str, Any]
    ready: bool
    hint_financial_docs: Optional[List[str]] = None


@router.get("/preview", response_model=WorkflowPreviewResponse)
async def api_preview_workflow(
    document_ids: List[str] = Query(...),
    period_labels: Optional[List[str]] = Query(default=None),
    user_id: str = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Preview only the uploaded documents explicitly selected for this run."""
    doc_ids = []
    for item in document_ids:
        for sub in item.split(","):
            if sub.strip():
                doc_ids.append(sub.strip())

    if not doc_ids:
        raise HTTPException(status_code=400, detail="At least one document_id is required")

    # 1. Load documents and verify ownership
    docs_result = await db.execute(select(Document).where(Document.id.in_(doc_ids)))
    documents = docs_result.scalars().all()
    found_ids = {doc.id for doc in documents}
    missing_ids = set(doc_ids) - found_ids
    if missing_ids:
        raise HTTPException(status_code=404, detail=f"Documents not found: {list(missing_ids)}")

    for doc in documents:
        if doc.owner_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Unauthorized access to document: {doc.id}"
            )

    canonical_entity = selected_sources(documents)
    financial_ids = [d.id for d in documents if not re.search(r"(?i)policy|covenant", d.original_filename)]

    # 3. Determine periods — prefer explicit param, then DB, then doc metadata
    periods_to_query: List[str] = []
    if period_labels:
        for item in period_labels:
            for sub in item.split(","):
                if sub.strip():
                    periods_to_query.append(sub.strip())

    if not periods_to_query:
        distinct_periods_res = await db.execute(
            select(FinancialDataRecord.period_label)
            .where(FinancialDataRecord.document_id.in_(financial_ids))
            .distinct()
        )
        periods_to_query = [p for p in distinct_periods_res.scalars().all() if p]

    if not periods_to_query:
        doc_periods = [
            d.reporting_period for d in documents
            if d.reporting_period and d.reporting_period not in ("Unknown Period", None)
        ]
        periods_to_query = sorted(set(doc_periods)) if doc_periods else []

    # 4. Fetch financial data records for selected docs
    periods_data: Dict[str, Any] = {}
    total_records = 0

    for period in periods_to_query:
        recs_result = await db.execute(
            select(FinancialDataRecord).where(
                FinancialDataRecord.document_id.in_(financial_ids),
                FinancialDataRecord.period_label == period
            )
        )
        records = recs_result.scalars().all()
        fields_dict = {k: float(v) for k,v in checked_values(documents, records).items()}
        periods_data[period] = {
            "record_count": len(records),
            "fields": fields_dict
        }
        total_records += len(records)

    return WorkflowPreviewResponse(
        entity_name=canonical_entity,
        periods=periods_data,
        ready=total_records > 0,
        hint_financial_docs=None
    )


from app.core.progress import active, tracking


@router.get("/progress/{token}")
async def workflow_progress(token: str, user_id: str = Depends(get_current_user)):
    return active.get((user_id, token), {})


@router.post("/start", response_model=WorkflowResponse)
async def api_start_workflow(
    request: WorkflowStartRequest,
    user_id: str = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Start a new financial analysis workflow with tenant isolation and entity derivation."""
    if not request.document_ids:
        raise HTTPException(status_code=400, detail="At least one document_id is required")

    # 1. Load all request.document_ids
    docs_result = await db.execute(
        select(Document).where(Document.id.in_(request.document_ids))
    )
    documents = docs_result.scalars().all()
    found_ids = {doc.id for doc in documents}
    missing_ids = set(request.document_ids) - found_ids
    if missing_ids:
        raise HTTPException(status_code=404, detail=f"Documents not found: {list(missing_ids)}")

    # 2 & 3. Verify every selected document belongs to the authenticated user -> HTTP 403
    for doc in documents:
        if doc.owner_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Unauthorized access to document {doc.id}"
            )

    canonical_entity = selected_sources(documents, request.entity_name)
    request.period_labels = list(dict.fromkeys(p.strip() for p in request.period_labels if p.strip()))
    if not request.period_labels:
        raise HTTPException(400, "Select a fiscal period.")
    financial_docs = [d for d in documents if not re.search(r"(?i)policy|covenant", d.original_filename)]
    financial_ids = {d.id for d in financial_docs}
    financial_data = {}
    for period in request.period_labels:
        records_result = await db.execute(
            select(FinancialDataRecord).where(
                FinancialDataRecord.document_id.in_(financial_ids),
                FinancialDataRecord.period_label == period
            )
        )
        records = records_result.scalars().all()
        checked_values(documents, records)
        financial_data[period] = list(records)

    # 3. ADD EMPTY-DATA VALIDATION:
    total_records = sum(len(records) for records in financial_data.values())
    if not total_records or not all(financial_data.values()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No structured financial data was found for the selected documents and period. Verify that the financial statement document has completed processing."
        )

    target = request.period_labels[0]
    selected = [d for d in documents if d.reporting_period in (None, "Unknown Period", target)
                or any(row.document_id == d.id for row in financial_data[target])]
    if any(d.reporting_period not in [None, "Unknown Period", *request.period_labels]
           and d not in selected for d in documents):
        raise HTTPException(400, "Deselect documents outside the requested fiscal periods.")
    try:
        from app.workflows.financial_workflow import start_workflow

        # Run the LangGraph workflow using the canonical entity
        with tracking(user_id, request.progress_id):
            result = await start_workflow(
                query=request.query,
                entity_name=canonical_entity,
                period_labels=request.period_labels,
                document_ids=request.document_ids,
                financial_data=financial_data,
                evidence_ids=[d.id for d in selected],
                statement_sources=source_evidence(selected, financial_data[target], target),
                user_id=user_id,
            )
    
        # Persist the workflow to the DB
        workflow = Workflow(
            id=result["workflow_id"],
            user_id=user_id,
            query=request.query,
            status=result["status"],
            state_data=jsonable_encoder(result)
        )
        db.add(workflow)

        # Add steps
        for step_name in result.get("steps_completed", []):
            db.add(WorkflowStep(workflow_id=workflow.id, step_name=step_name))

        # Add findings
        from app.models.finding import Finding
        from app.models.approval import Approval

        for f in result.get("verified_findings", []):
            finding = Finding(
                id=f["finding_id"],
                workflow_id=workflow.id,
                agent_name=f["agent_name"],
                finding_type=f["finding_type"],
                severity=f["severity"],
                claim_text=f["claim_text"],
                details=jsonable_encoder(f.get("details")),
                groundedness_status=f.get("groundedness_status"),
                confidence_score=f.get("confidence"),
                supporting_evidence=jsonable_encoder(f.get("supporting_evidence")),
                requires_human_review=True,
            )
            db.add(finding)

        # Add pending approvals
        for p in result.get("pending_approvals", []):
            approval = Approval(
                id=p["approval_id"],
                finding_id=p["finding_id"],
                workflow_id=workflow.id,
                status=p["status"],
            )
            db.add(approval)

        if workflow.status != "awaiting_approval" or result.get("report_html"):
            raise RuntimeError("Workflow did not stop for review")

        # Capture response values before commit to avoid MissingGreenlet on expired attributes
        wf_id = result["workflow_id"]
        wf_status = result["status"]
        wf_query = request.query
        wf_entity = result.get("entity_name") or canonical_entity
        wf_steps = result.get("steps_completed", [])
        wf_report_html = result.get("report_html")
        wf_state_data = jsonable_encoder(result)

        await db.commit()

        return WorkflowResponse(
            id=wf_id,
            status=wf_status,
            query=wf_query,
            entity_name=wf_entity,
            steps_completed=wf_steps,
            report_html=wf_report_html,
            state_data=wf_state_data
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error starting workflow: {e}", exc_info=True)
        raise HTTPException(500, "Workflow failed. Check the service logs.") from e


class ApprovalActionPayload(BaseModel):
    approved: bool
    feedback: Optional[str] = None


@router.get("/approvals")
async def list_pending_approvals(
    user_id: str = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Retrieve all findings awaiting human review for user's workflows."""
    from app.models.finding import Finding
    from app.models.approval import Approval
    
    # Only undecided findings on active review workflows belong in this queue.
    stmt = (
        select(Finding, Approval.id)
        .join(Workflow, Finding.workflow_id == Workflow.id)
        .join(Approval, Finding.id == Approval.finding_id)
        .where(
            Workflow.user_id == user_id,
            Workflow.status == "awaiting_approval", Approval.status == "PENDING"
        )
    )
    result = await db.execute(stmt)
    findings = result.all()

    response = []
    for f, approval_id in findings:
        title = (f.details or {}).get("title") if isinstance(f.details, dict) else None
        if f.finding_type == "analysis":
            title = "Financial ratios and interpretation"
        if not title:
            title = f"{f.agent_name.replace('_', ' ').title()} - {f.finding_type.title()} Finding"
            
        citations = []
        if isinstance(f.supporting_evidence, list):
            for e in f.supporting_evidence:
                if isinstance(e, dict) and "source" in e:
                    citations.append(str(e["source"]))
                elif isinstance(e, dict) and e.get("document_name"):
                    citations.append(str(e["document_name"]))
                elif isinstance(e, str):
                    citations.append(e)
                    
        response.append({
            "id": f.id,
            "workflow_id": f.workflow_id,
            "title": title,
            "description": f.claim_text,
            "ratios": f.details if f.finding_type == "analysis" else None,
            "severity": f.severity.upper() if f.severity else "MEDIUM",
            "confidence": f.confidence_score,
            "finding_type": f.finding_type,
            "groundedness": f.groundedness_status,
            "approval_id": approval_id,
            "citations": citations,
            "created_at": f.created_at.isoformat() if f.created_at else datetime.utcnow().isoformat()
        })
    return response


@router.post("/approvals/{finding_id}")
async def action_pending_approval(
    finding_id: str,
    payload: ApprovalActionPayload,
    user_id: str = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Approve or reject a finding."""
    from app.models.finding import Finding
    from app.models.approval import Approval
    from datetime import timezone
    
    f_res = await db.execute(
        select(Finding)
        .join(Workflow, Finding.workflow_id == Workflow.id)
        .where(Finding.id == finding_id, Workflow.user_id == user_id)
    )
    finding = f_res.scalar_one_or_none()
    if not finding:
        raise HTTPException(status_code=404, detail="Finding not found")
        
    appr_res = await db.execute(select(Approval).where(Approval.finding_id == finding_id))
    approval = appr_res.scalar_one_or_none()
    
    if not approval:
        raise HTTPException(404, "No approval request for this finding")
    from app.api.approvals import api_action_approval, ApprovalActionRequest
    action_str = "APPROVED" if payload.approved else "REJECTED"
    await api_action_approval(approval.id, ApprovalActionRequest(
        action=action_str, reviewer_notes=payload.feedback), user_id, db)
    return {"status": "ok", "action": action_str}


@router.get("/{workflow_id}", response_model=WorkflowResponse)
async def api_get_workflow(
    workflow_id: str,
    user_id: str = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get the status of a specific workflow."""
    from app.models.finding import Finding

    result = await db.execute(select(Workflow).where(Workflow.id == workflow_id, Workflow.user_id == user_id))
    workflow = result.scalar_one_or_none()

    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")

    steps_result = await db.execute(select(WorkflowStep).where(WorkflowStep.workflow_id == workflow_id))
    steps = steps_result.scalars().all()

    from app.api.reports import released
    ready = await released(db, workflow)
    # Load findings from DB
    findings_result = await db.execute(select(Finding).where(Finding.workflow_id == workflow_id))
    db_findings = findings_result.scalars().all()
    findings_out = [
        FindingOut(
            id=f.id,
            title=f.claim_text[:80] if f.claim_text else f.finding_type,
            description=(
                f.details.get("interpretation") if isinstance(f.details, dict) and f.details.get("interpretation")
                else f.claim_text or ""
            ),
            severity=f.severity or "low",
            citations=[],
        )
        for f in db_findings
    ]

    # Load documents linked to the workflow via state_data
    state = workflow.state_data or {}
    doc_ids_in_state = state.get("document_ids", [])
    docs_out: List[DocumentOut] = []
    if doc_ids_in_state:
        docs_result = await db.execute(select(Document).where(Document.id.in_(doc_ids_in_state)))
        docs_out = [
            DocumentOut(id=d.id, original_filename=d.original_filename)
            for d in docs_result.scalars().all()
        ]

    # Build execution log from steps_completed
    execution_log: List[ExecutionLogEntry] = []
    created_iso = workflow.created_at.isoformat() if workflow.created_at else datetime.utcnow().isoformat()
    agent_map = {
        "routing": "FinanceManager",
        "retrieval": "DocumentRetriever",
        "financial_analysis": "FinancialAnalyzer",
        "risk_assessment": "RiskAssessor",
        "compliance_check": "ComplianceAgent",
        "groundedness": "GroundednessService",
        "confidence": "ConfidenceScorer",
        "human_approval": "ApprovalGate",
        "report_generation": "ReportAgent",
    }
    step_msg_map = {
        "routing": "Workflow plan generated; specialist agents assigned.",
        "retrieval": "Relevant evidence retrieved from document corpus.",
        "financial_analysis": "Financial ratios and metrics computed.",
        "risk_assessment": "Risk indicators identified and quantified.",
        "compliance_check": "Compliance posture evaluated against regulatory thresholds.",
        "groundedness": "Findings cross-verified against source documents.",
        "confidence": "Confidence scores assigned to all findings.",
        "human_approval": "Human review gate evaluated.",
        "report_generation": "Intelligence report generated.",
    }
    for key, label in [("routing", "Finance Manager"), ("risk_assessment", "Risk Assessment"),
                       ("compliance_check", "Compliance"), ("groundedness", "Evidence verification")]:
        info = (state.get("agent_progress") or {}).get(label, {})
        if info.get("warning"):
            step_msg_map[key] = info["warning"] + " " + info.get("provider", "")
    for step in steps:
        execution_log.append(ExecutionLogEntry(
            timestamp=created_iso,
            agent=agent_map.get(step.step_name, step.step_name),
            message=step_msg_map.get(step.step_name, f"{step.step_name} completed."),
        ))

    return WorkflowResponse(
        id=workflow.id,
        status=workflow.status,
        query=workflow.query,
        entity_name=state.get("entity_name"),
        steps_completed=[s.step_name for s in steps],
        report_html=state.get("report_html") if ready else None,
        report_ready=ready,
        state_data={k: v for k, v in state.items() if k != "report_html" or ready},
        created_at=created_iso,
        findings=findings_out,
        documents=docs_out,
        execution_log=execution_log,
    )


@router.post("/{workflow_id}/resume", response_model=WorkflowResponse)
async def api_resume_workflow(
    workflow_id: str,
    user_id: str = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    await finish_review(db, workflow_id, user_id)
    return await api_get_workflow(workflow_id=workflow_id, user_id=user_id, db=db)


async def finish_review(db, workflow_id, user_id, automatic=False):
    """All decision endpoints resume through this single release path."""
    from app.workflows.financial_workflow import resume_workflow
    from sqlalchemy.orm.attributes import flag_modified

    result = await db.execute(select(Workflow).where(Workflow.id == workflow_id).with_for_update())
    workflow = result.scalar_one_or_none()

    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")

    if workflow.user_id != user_id:
        raise HTTPException(status_code=403, detail="Unauthorized access to workflow")

    if workflow.status != "awaiting_approval":
        if automatic:
            return
        raise HTTPException(
            status_code=400,
            detail=f"Workflow cannot be resumed because its status is '{workflow.status}' (expected 'awaiting_approval')"
        )

    from app.models.approval import Approval
    from app.models.finding import Finding
    # Check for unresolved pending approvals
    pending_res = await db.execute(
        select(Approval)
        .join(Finding, Approval.finding_id == Finding.id)
        .where(Finding.workflow_id == workflow_id, Approval.status == "PENDING")
    )
    if pending_res.scalars().all():
        if automatic:
            return
        raise HTTPException(
            status_code=400,
            detail="Cannot resume workflow: pending approvals must be decided first"
        )

    # Load all decisions
    all_apprs_res = await db.execute(
        select(Approval)
        .join(Finding, Approval.finding_id == Finding.id)
        .where(Finding.workflow_id == workflow_id)
    )
    decisions = [
        {
            "approval_id": a.id,
            "finding_id": a.finding_id,
            "status": a.status,
            "reviewer_notes": a.reviewer_notes,
            "decided_at": a.decided_at.isoformat() if a.decided_at else None,
        }
        for a in all_apprs_res.scalars().all()
    ]

    if not decisions or any(not d["decided_at"] for d in decisions):
        raise HTTPException(409, "Human review is incomplete.")
    try:
        resumed_result = await resume_workflow(
            workflow_id=workflow_id,
            user_id=user_id,
            approval_decisions=decisions,
        )

        workflow.status = resumed_result["status"]
        workflow.state_data = jsonable_encoder(resumed_result)
        flag_modified(workflow, "state_data")

        for step_name in resumed_result.get("steps_completed", []):
            step_check = await db.execute(
                select(WorkflowStep).where(
                    WorkflowStep.workflow_id == workflow_id,
                    WorkflowStep.step_name == step_name,
                )
            )
            if not step_check.scalar_one_or_none():
                db.add(WorkflowStep(workflow_id=workflow_id, step_name=step_name))

        from app.models.report import Report
        if workflow.status == "completed":
            db.add(Report(workflow_id=workflow_id, status="completed"))
        await db.commit()
    except Exception as e:
        logger.error(f"Error resuming workflow {workflow_id}: {e}", exc_info=True)
        raise HTTPException(500, "Workflow resume failed. Check the service logs.") from e
