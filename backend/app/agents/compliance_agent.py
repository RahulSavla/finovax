"""Compliance Agent.

Evaluates evidence against policies to generate compliance findings.
"""

import logging
import re
from decimal import Decimal
from typing import List, Optional
from pydantic import BaseModel, Field
import uuid

from app.core.llm_service import get_llm
from app.workflows.state import AgentFinding

logger = logging.getLogger(__name__)


class ComplianceFindingOutput(BaseModel):
    """A single compliance finding identified by the LLM."""
    claim_text: str = Field(..., description="The compliance finding or violation statement.")
    status: str = Field(..., description="'COMPLIANT', 'NON_COMPLIANT', 'PARTIALLY_COMPLIANT', or 'INSUFFICIENT_EVIDENCE'")
    severity: str = Field(..., description="'low', 'medium', 'high', or 'critical'")
    policy_reference: str = Field(..., description="Reference to the specific rule or policy.")
    confidence: float = Field(..., description="Confidence in this finding (0.0 to 1.0)")
    requires_human_review: bool = Field(..., description="True if a violation is detected or confidence is low.")


class ComplianceResponse(BaseModel):
    """Structured list of compliance findings."""
    findings: List[ComplianceFindingOutput] = Field(default_factory=list)


class ComplianceAgent:
    """Agent that checks organizational rules/policies against financial data."""

    def __init__(self, llm_service=None):
        self.llm = get_llm()
        self.structured_llm = self.llm.with_structured_output(ComplianceResponse)

    async def check(
        self,
        entity_name: str,
        period_label: str,
        raw_data_dict: dict,
        evidence: list[dict],
        ratios: Optional[dict] = None
    ) -> List[AgentFinding]:
        """Perform compliance check against covenants and policies found in evidence."""
        logger.info(f"Compliance Agent running for {entity_name} ({period_label})")

        agent_findings: List[AgentFinding] = []

        # A missing value is a document coverage problem, never proof of a breach.
        def record(claim, reference, status="INSUFFICIENT_EVIDENCE", severity="medium"):
            agent_findings.append({
                "finding_id": str(uuid.uuid4()), "agent_name": "compliance_check",
                "finding_type": "compliance", "severity": severity, "claim_text": claim,
                "details": {"status": status, "policy_reference": reference},
                "supporting_evidence": evidence, "requires_human_review": True,
                "review_reason": "Verify the source amounts, policy scope and any approvals.",
                "confidence": 0.8,
            })

        missing = [key for key in ("revenue", "net_income", "total_assets", "total_equity")
                   if raw_data_dict.get(key) is None]
        if missing:
            record("Missing financial inputs for this review: " + ", ".join(missing),
                   "Data completeness")
        policies = [e for e in evidence if e.get("source_kind") == "policy"
                    or re.search("policy|covenant", e.get("document_name", ""), re.I)]
        if not policies:
            record("No policy document selected. Supply the applicable agreement to assess compliance.",
                   "Policy coverage")
            return agent_findings

        def body(items):
            return " ".join(" ".join(e.get("passage_text", "").split()) for e in items)
        policy = body(policies)
        narrative = body([e for e in evidence if e not in policies])
        # Use the exact same Decimal operands as the main calculator.
        from app.analysis.ratios import FinancialRatioCalculator
        exact = FinancialRatioCalculator().calculate_all(raw_data_dict)
        checks = [
            ("101", "Current ratio", exact["current_ratio"].value, "minimum", "x"),
            ("102", "Cash and equivalents", raw_data_dict.get("cash_and_equivalents"), "minimum", "USD"),
            ("103", "Debt to equity", exact["debt_to_equity"].value, "below", "x"),
            ("104", "Interest coverage", exact["interest_coverage"].value, "minimum", "x"),
            ("105", "Capital expenditure", raw_data_dict.get("capital_expenditure"), "approval", "USD"),
        ]
        found_rule = False
        for code, label, amount, comparison, unit in checks:
            clauses = re.findall(rf"\bC-{code}\b((?:(?!\bC-\d{{3}}\b).){{0,380}})", policy, re.I)
            if not clauses:
                continue
            pattern = r"USD\s*([\d,]+(?:\.\d+)?)" if unit == "USD" else r"(\d+(?:\.\d+)?)\s*x\b"
            expected = {"101": r"current ratio", "102": r"cash", "103": r"debt|leverage",
                        "104": r"interest coverage", "105": r"capital expenditure"}
            # Overlapping chunks may repeat just the title before the complete rule.
            limits = {Decimal(match[1].replace(",", "")) for block in clauses
                      if re.search(expected[code], block, re.I)
                      and (match := re.search(pattern, block, re.I))}
            if not limits:
                continue
            found_rule = True
            ref = "C-" + code
            if len(limits) > 1:
                record(f"{ref} has conflicting thresholds. Confirm the applicable policy version.", ref)
                continue
            threshold = limits.pop()
            if amount is None:
                record(f"{ref} — Cannot check {label.lower()} without the underlying amounts.", ref)
                continue
            value = Decimal(str(amount))
            if comparison == "approval":
                if abs(value) > threshold:
                    record(f"{ref} — {label} USD {abs(value):,.2f} exceeds USD {threshold:,.2f}. "
                           "Confirm prior written authorization. The amount alone cannot establish a breach.",
                           ref, "AUTHORIZATION_REQUIRED")
            elif ((comparison == "minimum" and value < threshold) or
                  (comparison == "below" and value >= threshold)):
                measure = f"USD {value:,.2f}" if unit == "USD" else f"{value:.4f}x"
                target = f"USD {threshold:,.2f}" if unit == "USD" else f"{threshold}x"
                rule = "at least" if comparison == "minimum" else "below"
                record(f"{ref} — {label} {measure} is outside the stated limit ({rule} {target}). "
                       "Confirm applicability for the reporting period.", ref, "REVIEW_REQUIRED", "high")

        # A policy dated after the filing cannot substantiate a historical violation.
        if found_rule:
            from datetime import datetime
            def date_in(text, pattern):
                match = re.search(pattern + r"\s*:?\s*(\d{1,2} [A-Za-z]+ \d{4}|[A-Za-z]+ \d{1,2},? \d{4})", text, re.I)
                if match:
                    for fmt in ("%B %d %Y", "%d %B %Y"):
                        try:
                            return datetime.strptime(match[1].replace(",", ""), fmt).date()
                        except ValueError:
                            continue
            end = date_in(narrative, "fiscal year ended")
            effective = date_in(policy, r"effective(?: date)?")
            if effective and end and effective > end:
                record(f"Policy effective {effective} follows the reporting date {end}. "
                       "Confirm the version in force before treating any flag as a violation.",
                       "Policy effective date", severity="high")
            customer = re.search(r"largest [^.]{0,55}customer [^.]{0,35}?(\d+(?:\.\d+)?)%", narrative, re.I)
            disclosure = re.search(r"(?:customer|concentration)[^.]{0,110}?(?:more than|exceeding|above)\s+(\d+(?:\.\d+)?)%", policy, re.I)
            if customer and disclosure and Decimal(customer[1]) > Decimal(disclosure[1]):
                record(f"Customer concentration {customer[1]}% exceeds {disclosure[1]}%. Verify Audit Committee disclosure.",
                       "Customer concentration", "DISCLOSURE_REQUIRED")
            exposure = re.search(r"potential damages of up to USD\s*([\d,]+)", narrative, re.I)
            escalation = re.search(r"legal exposure (?:above|exceeding) USD\s*([\d,]+)", policy, re.I)
            if exposure and escalation and Decimal(exposure[1].replace(",", "")) > Decimal(escalation[1].replace(",", "")):
                record(f"Potential damages up to USD {exposure[1]} exceed USD {escalation[1]}. "
                       "Verify escalation and disclosure. The exposure is contingent.",
                       "Litigation disclosure", "ESCALATION_REQUIRED", "high")

        # Unstructured policies can still be reviewed with the configured model.
        if found_rule:
            if not agent_findings:
                record("No exception detected in the recognized limits. Verify policy coverage and dates.",
                       "Policy scope", "REVIEW_REQUIRED")
            return agent_findings
        if not policy.strip():
            record("No readable policy terms were found.", "Policy coverage")
            return agent_findings

        evidence_lines = []
        for i, ev in enumerate(evidence, 1):
            text = ev.get("passage_text", ev.get("text", ""))
            source = ev.get("document_name", "unknown")
            evidence_lines.append(f"[{i}] {source}: {text[:300]}")
        evidence_block = "\n".join(evidence_lines) or "No textual evidence provided."

        ratio_summary = ""
        if ratios:
            ratio_summary = "\n".join([f"- {k}: {v.get('value_rounded', v.get('value'))}" for k, v in ratios.items() if isinstance(v, dict)])

        prompt = f"""You are the Compliance Agent for FinovaX.
Check the provided evidence and financial ratios for {entity_name} ({period_label}) against any stated company policies, regulations, or rules found within the evidence itself.

Financial Ratios:
{ratio_summary}

Evidence from Documents:
{evidence_block}

Instructions:
1. Identify any stated policies/rules in the evidence (e.g. 'Cash reserves must remain above $250k', 'Current ratio >= 1.25').
2. Evaluate if the company is compliant with those policies based on the evidence and financial metrics.
3. Produce a list of structured compliance findings.
4. DO NOT invent policies. If no policies are mentioned in the evidence, return an empty list.
5. Set requires_human_review to True for ANY NON_COMPLIANT findings.
"""
        
        if not evidence:
            return agent_findings

        try:
            response = await self.structured_llm.ainvoke(prompt)
            for f in response.findings:
                if f.status == "INSUFFICIENT_EVIDENCE" and f.severity == "low":
                    continue
                agent_findings.append({
                    "finding_id": str(uuid.uuid4()),
                    "agent_name": "compliance_check",
                    "finding_type": "compliance",
                    "severity": f.severity.lower(),
                    "claim_text": "Unverified policy interpretation — " + f.claim_text,
                    "details": {
                        "status": "REVIEW_REQUIRED",
                        "policy_reference": f.policy_reference,
                    },
                    "supporting_evidence": evidence,
                    "requires_human_review": f.requires_human_review,
                    "review_reason": "Policy violation detected." if f.requires_human_review else None,
                    "confidence": f.confidence,
                })
        except Exception as e:
            logger.warning("Policy review unavailable: %s", type(e).__name__)
        if not agent_findings:
            record("Policy terms could not be checked automatically. Verify the original policy.", "Policy coverage")

        return agent_findings
