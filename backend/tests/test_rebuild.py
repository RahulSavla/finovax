from decimal import Decimal
from app.analysis.ratios import FinancialRatioCalculator
from app.services.confidence import calculate_confidence


def test_equity_multiplier():
    calc = FinancialRatioCalculator()
    data = {"total_assets": Decimal("140000000"), "total_equity": Decimal("25000000")}
    assert calc.calculate_all(data)["equity_multiplier"].value == Decimal("5.6")
    assert not calc.equity_multiplier({}).is_valid
    assert not calc.equity_multiplier(dict(data, total_equity=0)).is_valid


def test_similarity_direction():
    def score(values):
        finding = {"confidence": 0.6, "supporting_evidence": [{"retrieval_score": s} for s in values]}
        return calculate_confidence([finding])[0]["confidence"]
    assert score([0.1, 0.95]) == score([0.95]) > score([0.1])
