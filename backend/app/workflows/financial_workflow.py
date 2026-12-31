"""Milestone 3 – LangGraph financial workflow.

This module defines the end‑to‑end LangGraph workflow that wires together the six agents
required by the FINOVAX architecture.
"""

from __future__ import annotations

import logging
import uuid
import asyncio
from typing import Literal, Any, Dict, List

from langgraph.graph import START, END, StateGraph

from app.workflows.state import WorkflowState, EvidenceChunk, AgentFinding, ApprovalRecord
from app.agents.finance_manager import FinanceManagerAgent
from app.agents.document_retrieval_agent import DocumentRetrievalAgent
from app.agents.financial_analysis import FinancialAnalysisAgent
from app.agents.risk_agent import RiskAssessmentAgent, benchmark_risks
from app.core.progress import running, update, current
from app.agents.compliance_agent import ComplianceAgent
from app.agents.report_agent import ReportGenerationAgent
from app.services.groundedness import GroundednessService
from app.services.confidence import calculate_confidence
from app.core.llm_service import get_llm
from app.workflows.checkpointer import get_checkpointer

logger = logging.getLogger(__name__)


def _generate_workflow_id() -> str:
    return str(uuid.uuid4())

# ---------------------------------------------------------------------------
# LangGraph Nodes
# ---------------------------------------------------------------------------

async def finance_manager_node(state: WorkflowState) -> dict:
    """Decide which specialist agents to run and what to search for."""
    manager = FinanceManagerAgent()
    with running("Finance Manager"):
        plan = await manager.plan_workflow(state.get("query", ""))
    plan.assigned_agents = list(dict.fromkeys([*plan.assigned_agents, "financial_analysis", "risk_assessment"]))
    if "compliance_check" not in plan.assigned_agents and ("compliance" in state.get("query", "").lower() or any(e.get("source_kind") == "policy" for e in state.get("statement_sources", []))):
        plan.assigned_agents.append("compliance_check")
    plan.search_queries = plan.search_queries[:3] or [state.get("query", "")]
    
    state["assigned_agents"] = plan.assigned_agents
    state["query_type"] = plan.query_type
    # Store search queries temporarily in state if we want to pass them to retriever
    state["search_queries"] = plan.search_queries
    
    state.setdefault("steps_completed", []).append("routing")
    return {"assigned_agents": plan.assigned_agents, "query_type": plan.query_type, "search_queries": plan.search_queries, "steps_completed": state["steps_completed"]}

async def retrieval_node(state: WorkflowState) -> dict:
    """Retrieve evidence based on the manager's search queries.

    Tenant isolation: owner_id (= user_id from state) is forwarded to
    DocumentRetrievalAgent which passes it to ChromaDB as a hard filter.
    """
    retriever = DocumentRetrievalAgent()
    queries = state.get("search_queries", [state.get("query", "")])
    doc_ids = state.get("evidence_ids") or state.get("document_ids", [])
    owner_id = state.get("user_id", "")

    if not owner_id:
        raise RuntimeError(
            "Workflow state is missing user_id — cannot enforce tenant isolation in retrieval"
        )

    with running("Document Retrieval"):
        evidence_dicts = await retriever.retrieve(queries, owner_id=owner_id, document_ids=doc_ids)

    sources = list(state.get("statement_sources", []))
    seen = {item.get("chunk_id") for item in sources if item.get("chunk_id")}
    evidence_dicts = sources + [item for item in evidence_dicts
                                if (not doc_ids or item.get("document_id") in doc_ids) and item.get("chunk_id") not in seen]
    if not evidence_dicts:
        update("Document Retrieval", "No matching passages")
    state["retrieved_evidence"] = evidence_dicts
    state.setdefault("steps_completed", []).append("retrieval")
    return {"retrieved_evidence": evidence_dicts, "steps_completed": state["steps_completed"]}



async def specialist_agents_node(state: WorkflowState) -> dict:
    """Run assigned specialist agents (Analysis, Risk, Compliance) in parallel.
    
    Financial Analysis runs first (produces ratios), then Risk and Compliance
    run concurrently using asyncio.gather() for speed.
    """
    assigned = set(state.get("assigned_agents", [])) | {"financial_analysis", "risk_assessment"}
    all_findings = state.get("findings", [])
    steps_completed = list(state.get("steps_completed", []))

    periods = state.get("period_labels", [])
    current_period = periods[0] if periods else "Unknown"
    prior_period = periods[1] if len(periods) > 1 else None

    raw_records_current = state.get("financial_data", {}).get(current_period, [])
    raw_records_prior = state.get("financial_data", {}).get(prior_period, []) if prior_period else None

    entity_name = state.get("entity_name", "Unknown")
    evidence = state.get("retrieved_evidence", [])
    
    # 1. Financial Analysis runs first — it produces ratios used by Risk and Compliance
    ratios = {}
    if "financial_analysis" in assigned:
        try:
            update("Financial Analysis", "Running")
            analysis_agent = FinancialAnalysisAgent(llm_service=get_llm())
            finding = await analysis_agent.analyze(
                records_current=raw_records_current,
                entity_name=entity_name,
                period_label=current_period,
                records_prior=raw_records_prior,
                prior_period_label=prior_period,
                retrieved_evidence=evidence,
            )
            ratios = finding.ratios
            agg_finding: AgentFinding = {
                "finding_id": str(uuid.uuid4()),
                "agent_name": "financial_analysis",
                "claim_text": f"Review {entity_name} ({current_period}). {finding.interpretation}",
                "finding_type": "analysis",
                "severity": "low",
                "details": finding.ratios,
                "trends": finding.trends,
                "data_completeness": finding.data_completeness,
                "supporting_evidence": evidence,
                "requires_human_review": finding.requires_human_review,
                "review_reason": finding.review_reason,
                "interpretation": finding.interpretation,
            }
            all_findings.append(agg_finding)
            steps_completed.append("financial_analysis")
            update("Financial Analysis", "Finished", provider="Decimal")
        except Exception as e:
            update("Financial Analysis", "Failed")
            raise RuntimeError("Financial analysis failed. Check statement data.") from e

    # The same reconciled amounts drive the ratios and compliance tests.
    raw_data_dict = getattr(analysis_agent, "current_values", {})
    rules = benchmark_risks(getattr(analysis_agent, "exact_ratios", {}), evidence, current_period)
    all_findings.extend(rules)
    update("Risk Assessment", "Running", rules=len(rules))

    # 3. Run Risk Assessment and Compliance in parallel
    async def _run_risk():
        if "risk_assessment" not in assigned:
            return [], None
        try:
            risk_agent = RiskAssessmentAgent()
            findings = await risk_agent.assess(
                entity_name=entity_name,
                period_label=current_period,
                ratios=ratios,
                evidence=evidence
            )
            return findings, "risk_assessment"
        except Exception as e:
            logger.error(f"Risk assessment agent failed: {e}", exc_info=True)
            return [], None

    async def _run_compliance():
        if "compliance_check" not in assigned:
            return [], None
        try:
            comp_agent = ComplianceAgent()
            findings = await comp_agent.check(
                entity_name=entity_name,
                period_label=current_period,
                raw_data_dict=raw_data_dict,
                evidence=evidence,
                ratios=ratios
            )
            return findings, "compliance_check"
        except Exception as e:
            logger.error(f"Compliance agent failed: {e}", exc_info=True)
            return [], None

    async def run_agent(label, function):
        with running(label):
            findings, step = await function()
        if not step:
            update(label, "Failed" if label == "Risk Assessment" or "compliance_check" in assigned else "Skipped")
        return findings, step

    risk_result, comp_result = await asyncio.gather(
        run_agent("Risk Assessment", _run_risk), run_agent("Compliance", _run_compliance))

    risk_findings, risk_step = risk_result
    if risk_findings:
        all_findings.extend(risk_findings)
    if risk_step:
        steps_completed.append(risk_step)

    comp_findings, comp_step = comp_result
    if comp_findings:
        all_findings.extend(comp_findings)
    if comp_step:
        steps_completed.append(comp_step)

    return {"findings": all_findings, "steps_completed": steps_completed}


async def groundedness_node(state: WorkflowState) -> dict:
    verifier = GroundednessService()
    with running("Evidence verification"):
        verified = await verifier.verify_findings(state.get("findings", []))
    count = sum(f.get("groundedness_status") == "UNVERIFIED" for f in verified)
    if count:
        update("Evidence verification", f"{count} unverified")
    
    state["verified_findings"] = verified
    state.setdefault("steps_completed", []).append("groundedness")
    return {"verified_findings": verified, "steps_completed": state["steps_completed"]}

async def confidence_node(state: WorkflowState) -> dict:
    confident = calculate_confidence(state.get("verified_findings", []))
    
    for finding in confident:
        finding["requires_human_review"] = True
        if not finding.get("review_reason"):
            finding["review_reason"] = "Confirm this finding before report generation."
    state["verified_findings"] = confident
    state.setdefault("steps_completed", []).append("confidence")
    return {"verified_findings": confident, "steps_completed": state["steps_completed"]}

def human_approval_node(state: WorkflowState) -> dict:
    """Queue every finding, even a clean analysis. No implicit releases."""
    pending = list(state.get("pending_approvals", []))
    existing_finding_ids = {p["finding_id"] for p in pending}
    for f in state.get("verified_findings", []):
        if f["finding_id"] not in existing_finding_ids:
            pending.append({
                "approval_id": str(uuid.uuid4()),
                "finding_id": f["finding_id"],
                "status": "PENDING",
                "reviewer_notes": None,
                "decided_at": None,
            })
            existing_finding_ids.add(f.get("finding_id"))

    if not pending:
        raise ValueError("No findings available for human review")
    has_pending = any(p["status"] == "PENDING" for p in pending)
    new_status = "awaiting_approval" if has_pending else "running"

    steps = list(state.get("steps_completed", []))
    if "human_approval" not in steps:
        steps.append("human_approval")

    update("Human review", "Awaiting decision" if has_pending else "Not required")
    update("Report Generation", "Paused" if has_pending else "Running")
    return {
        "agent_progress": current.get() or state.get("agent_progress", {}),
        "pending_approvals": pending,
        "status": new_status,
        "steps_completed": steps,
    }


def report_generation_node(state: WorkflowState) -> dict:
    findings = state.get("verified_findings") or []
    approvals = state.get("pending_approvals") or []
    progress = dict(state.get("agent_progress", {}))
    steps = list(state.get("steps_completed", []))
    disposition = review_status(findings, approvals)
    html = None
    if disposition == "completed":
        notes = {a["finding_id"]: a.get("reviewer_notes") for a in approvals}
        reviewed = [dict(f, reviewer_notes=notes[f["finding_id"]]) for f in findings]
        html = ReportGenerationAgent().generate_html_report(
            entity_name=state.get("entity_name", "Unknown"),
            period_label=(state.get("period_labels") or ["Unknown"])[0],
            findings=reviewed,
        )
        if "report_generation" not in steps:
            steps.append("report_generation")
    progress["Human review"] = {"status": disposition if not html else "Approved"}
    progress["Report Generation"] = {"status": "Finished" if html else "Withheld"}
    return {"agent_progress": progress, "report_html": html, "status": disposition,
            "steps_completed": steps}


def review_status(findings, approvals):
    """Require a one-to-one decision for the complete reviewed snapshot."""
    ids = {f.get("finding_id") for f in findings}
    if (not ids or None in ids or len(ids) != len(findings) or len(approvals) != len(ids)
            or ids != {a.get("finding_id") for a in approvals}):
        return "awaiting_approval"
    statuses = {a.get("status") for a in approvals}
    if statuses == {"APPROVED"}:
        return "completed"
    if not statuses <= {"APPROVED", "REJECTED", "NEEDS_REVISION"}:
        return "awaiting_approval"
    return "rejected" if "REJECTED" in statuses else "needs_revision"


# ---------------------------------------------------------------------------
# Build the LangGraph graph
# ---------------------------------------------------------------------------

def build_financial_workflow() -> StateGraph:
    graph = StateGraph(WorkflowState)

    graph.add_node("finance_manager", finance_manager_node)
    graph.add_node("retriever", retrieval_node)
    graph.add_node("specialist_agents", specialist_agents_node)
    graph.add_node("groundedness", groundedness_node)
    graph.add_node("confidence", confidence_node)
    graph.add_node("human_approval", human_approval_node)
    graph.add_node("report_generation", report_generation_node)

    graph.add_edge(START, "finance_manager")
    graph.add_edge("finance_manager", "retriever")
    graph.add_edge("retriever", "specialist_agents")
    graph.add_edge("specialist_agents", "groundedness")
    graph.add_edge("groundedness", "confidence")
    graph.add_edge("confidence", "human_approval")
    
    # Conditional edge for approval
    def _approval_router(state: WorkflowState) -> str:
        if state.get("status") == "awaiting_approval":
            pending = state.get("pending_approvals", [])
            if any(p.get("status") == "PENDING" for p in pending):
                return "pause"
        return "continue"

    graph.add_conditional_edges(
        "human_approval",
        _approval_router,
        {"pause": END, "continue": "report_generation"},
    )

    graph.add_edge("report_generation", END)

    return graph


async def start_workflow(
    query: str,
    entity_name: str,
    period_labels: List[str],
    document_ids: List[str],
    financial_data: Dict[str, List[Any]],
    user_id: str = "",
    checkpointer: Any = None,
    evidence_ids=None,
    statement_sources=None,
) -> dict:
    """Create a fresh workflow state and run the graph with checkpoint persistence.

    Args:
        query: The user's analysis question.
        entity_name: Company / entity name derived from documents.
        period_labels: Reporting periods (e.g. ["FY2024", "FY2023"]).
        document_ids: IDs of documents to analyse (pre-validated as owned by user).
        financial_data: Structured financial records keyed by period_label.
        user_id: Authenticated user's ID — stored in state and forwarded to the
            retrieval node so ChromaDB queries are always tenant-scoped.
        checkpointer: Optional custom checkpointer (defaults to persistent SqliteCheckpointSaver).
    """
    if not user_id:
        raise ValueError("user_id is required to enforce tenant isolation in the workflow")

    # Only put data on checkpoint channels. ORM objects and extraction service
    # instances cannot be serialized by LangGraph's default msgpack serializer.
    fields = ("id", "document_id", "chunk_id", "entity_name", "period_label",
              "field_name", "value", "unit", "source_page", "source_sheet",
              "source_row", "extraction_method", "confidence")
    financial_data = {
        period: [dict(row) if isinstance(row, dict) else
                 {key: getattr(row, key, None) for key in fields} for row in rows]
        for period, rows in financial_data.items()
    }
    wf_id = _generate_workflow_id()
    init_state: WorkflowState = {
        "workflow_id": wf_id,
        "user_id": user_id,
        "query": query,
        "query_type": "analysis",
        "entity_name": entity_name,
        "period_labels": period_labels,
        "document_ids": document_ids,
        "evidence_ids": evidence_ids or document_ids,
        "statement_sources": statement_sources or [],
        "financial_data": financial_data,
        "steps_completed": [],
        "status": "running",
        "messages": [],
    }

    cp = checkpointer if checkpointer is not None else get_checkpointer()
    graph = build_financial_workflow()
    compiled = graph.compile(checkpointer=cp)

    config = {"configurable": {"thread_id": wf_id}}
    return await compiled.ainvoke(init_state, config=config)


async def resume_workflow(
    workflow_id: str,
    user_id: str,
    approval_decisions: Optional[List[dict]] = None,
    checkpointer: Any = None,
) -> dict:
    """Resume an awaiting_approval workflow from its persistent checkpoint.

    Args:
        workflow_id: Unique thread identifier of the workflow.
        user_id: Authenticated user ID (strictly verified against state for tenant isolation).
        approval_decisions: List of decision dicts updating pending approvals.
        checkpointer: Optional checkpointer instance.
    """
    if not user_id:
        raise ValueError("user_id is required for authorized workflow resumption")

    cp = checkpointer if checkpointer is not None else get_checkpointer()
    config = {"configurable": {"thread_id": workflow_id}}

    tuple_data = await cp.aget_tuple(config)
    if not tuple_data:
        raise ValueError(f"No checkpoint found for workflow ID {workflow_id}")

    channel_vals = tuple_data.checkpoint.get("channel_values", {})
    state = channel_vals.get("__root__", channel_vals)

    # Strictly enforce tenant authorization
    wf_owner = state.get("user_id")
    if wf_owner and wf_owner != user_id:
        raise PermissionError(f"User {user_id} is not authorized to resume workflow {workflow_id}")

    graph = build_financial_workflow()
    compiled = graph.compile(checkpointer=cp)

    pending = list(state.get("pending_approvals", []))
    if not pending:
        raise ValueError("No review records found")
    if approval_decisions:
        dec_by_appr = {d.get("approval_id"): d for d in approval_decisions if d.get("approval_id")}

        for p in pending:
            d = dec_by_appr.get(p.get("approval_id"))
            if d:
                p["status"] = d.get("status", "PENDING")
                p["reviewer_notes"] = d.get("reviewer_notes")
                p["decided_at"] = d.get("decided_at")

    has_pending = any(p.get("status") == "PENDING" for p in pending)
    new_status = "awaiting_approval" if has_pending else "running"

    await compiled.aupdate_state(
        config,
        {"pending_approvals": pending, "status": new_status},
        as_node="human_approval",
    )

    if not has_pending:
        return await compiled.ainvoke(None, config=config)
    else:
        latest = await cp.aget_tuple(config)
        l_vals = latest.checkpoint.get("channel_values", {})
        return l_vals.get("__root__", l_vals)


__all__ = [
    "build_financial_workflow",
    "start_workflow",
    "resume_workflow",
    "human_approval_node",
    "report_generation_node",
    "retrieval_node",
]
