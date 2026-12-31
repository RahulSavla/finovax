"""Regression cases for statement selection, report arithmetic and human review."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.agents.compliance_agent import ComplianceAgent
from app.agents.report_agent import ReportGenerationAgent
from app.analysis.ratios import FinancialRatioCalculator
from app.api.workflows import checked_values, selected_sources
from app.extraction.normalizer import FinancialDataNormalizer
from app.models.document import DocumentStatus
from app.workflows.financial_workflow import report_generation_node


@pytest.mark.parametrize("statuses", [
    [], ["APPROVED"], ["APPROVED", "PENDING"], ["REJECTED", "APPROVED"],
    ["APPROVED", "NEEDS_REVISION"], ["APPROVED", "APPROVED", "APPROVED"],
])
def test_render_never_runs_without_all_decisions(statuses):
    state = dict(verified_findings=[{"finding_id": "0"}, {"finding_id": "1"}],
                 pending_approvals=[dict(finding_id=str(i), status=s) for i, s in enumerate(statuses)])
    with patch.object(ReportGenerationAgent, "generate_html_report") as render:
        assert report_generation_node(state)["report_html"] is None
        render.assert_not_called()


def test_reviewed_snapshot_and_escaped_notes():
    finding = {"finding_id": "a", "finding_type": "analysis", "details": {}}
    decision = dict(finding_id="a", status="APPROVED", reviewer_notes="<reviewed>")
    result = report_generation_node(dict(verified_findings=[finding], pending_approvals=[decision]))
    assert result["status"] == "completed"
    assert "&lt;reviewed&gt;" in result["report_html"]
    assert "reviewer_notes" not in finding


def test_incomplete_reports_omit_charts_and_explain_na():
    calc = FinancialRatioCalculator()
    agent = ReportGenerationAgent()
    data = dict(revenue=125, gross_profit=73, net_income=1, operating_profit=0, interest_expense=15)
    ratios = {k: v.to_dict() for k, v in calc.calculate_all(data).items()}
    assert ratios["interest_coverage"]["value"] == 0
    assert "total_assets" in agent._ratio_table(ratios)
    assert "DuPont" not in agent._charts(ratios)
    assert "Hexagon" not in agent._charts(ratios)
    data.update(total_assets=140, total_equity=25, total_debt=85)
    ratios = {k: v.to_dict() for k, v in calc.calculate_all(data).items()}
    assert "5.60x" in agent._charts(ratios)
    assert ratios["return_on_equity"]["value"] == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("total", [None, 89])
async def test_requested_year_and_total_debt(total):
    rows = [["Line item", "FY2023", "FY2024"], ["Current portion of borrowings", 10, 15],
            ["Long-term borrowings", 32, 70], ["Net Income", 12, -1]]
    if total:
        rows.append(["Total Debt", 42, total])
    records = await FinancialDataNormalizer().extract_from_excel(
        {"Balance Sheet": rows, "Key Ratios": [["Net Income", 333]]}, "id", "Example", "FY2024")
    fields = {r.field_name: r.value for r in records}
    assert fields["total_debt"] == (total or 85)
    assert fields["net_income"] == -1


def test_reject_mixed_companies_currencies_and_disagreeing_statements():
    def doc(id_, name, text):
        return SimpleNamespace(id=id_, entity_name=name, original_filename=id_, document_type="csv",
                               status=DocumentStatus.COMPLETED, chunks=[SimpleNamespace(content=text, chunk_index=0)])
    a = doc("one", "Example", "Amount_INR_Crores")
    b = doc("two", "Example", "Amount_USD")
    with pytest.raises(HTTPException):
        selected_sources([a, b])
    with pytest.raises(HTTPException):
        selected_sources([a], "Other")
    with pytest.raises(HTTPException):
        checked_values([a, b], [SimpleNamespace(document_id=d.id, value=Decimal(v),
            field_name="revenue", period_label="FY2024") for d, v in [(a, 4), (b, 5)]])


@pytest.mark.asyncio
async def test_split_policy_and_effective_date():
    with patch("app.agents.compliance_agent.get_llm"):
        agent = ComplianceAgent()
    data = dict(revenue=125, net_income=1, total_assets=140, total_debt=85, total_equity=25,
                capital_expenditure=-14)
    missing = await agent.check("Example", "FY2024", data, [])
    assert missing[0]["details"]["status"] == "INSUFFICIENT_EVIDENCE"
    findings = await agent.check("Example", "FY2024", data, [
        dict(source_kind="context", passage_text="Fiscal year ended March 31, 2024"),
        dict(source_kind="policy", passage_text="Effective 1 April 2024. C-103 Debt"),
        dict(source_kind="policy", passage_text="C-103 Debt to equity below 3.0x. C-105 Capital expenditure above USD 12"),
    ])
    assert {f["details"]["policy_reference"] for f in findings} == {
        "C-103", "C-105", "Policy effective date"}
    assert all(f["details"]["status"] != "NON_COMPLIANT" for f in findings)
