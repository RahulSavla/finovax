from decimal import Decimal
from types import SimpleNamespace

from app.schemas.documents import Citation
from app.services.statement_chat import answer_from_rows


def record(key, value, doc="a", period="FY2024"):
    return SimpleNamespace(document_id=doc, entity_name="Example", period_label=period,
                           field_name=key, source_row=key.replace("_", " "), value=Decimal(value), unit="USD")


def source(text, doc="a"):
    return Citation(citation_id="[5]", document_id=doc, document_name="example.xlsx",
                    document_type="xlsx", chunk_id=doc, passage_text=text, retrieval_score=.75)


def test_revenue_and_overlapping_passages():
    passage = source("Revenue | 125000000")
    result, cited = answer_from_rows("Total revenue?", [record("revenue", 125000000)], [passage, passage])
    assert "125,000,000 USD [1]" in result
    assert len(cited) == 1 and cited[0].citation_id == "[1]"


def test_ratio_and_screen():
    rows = [record("total_debt", 85), record("total_equity", 25)]
    evidence = [source("Total Debt | 85\nTotal Equity | 25")]
    assert "3.40×" in answer_from_rows("Debt-to-equity ratio?", rows, evidence)[0]
    assert "Review" in answer_from_rows("What risks stand out?", rows, evidence)[0]
    assert answer_from_rows("What risks stand out?", rows, [source("Total Debt | 85")]) is None


def test_do_not_guess_or_mix_filings():
    rows = [record("revenue", 100)]
    passages = [source("Revenue | 100")]
    for question in ("Forecast revenue", "Revenue FY2023", "Who audited this?", "Net margin?"):
        assert answer_from_rows(question, rows, passages) is None
    assert answer_from_rows("Revenue?", rows, [source("Revenue | 1000")]) is None
    assert answer_from_rows("Revenue?", rows, [source("Revenue | 100", "other")]) is None
    assert answer_from_rows("Revenue?", rows + [record("revenue", 200, "b")], passages) is None
    assert answer_from_rows("Revenue?", rows + [record("revenue", 200)], [source("Revenue | 100\nRevenue | 200")]) is None


def test_zero_denominator():
    rows = [record("total_debt", 85), record("total_equity", 0)]
    assert answer_from_rows("D/E?", rows, [source("Total Debt | 85\nTotal Equity | 0")]) is None

