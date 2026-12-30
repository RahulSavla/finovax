import asyncio
import pytest
from decimal import Decimal
from unittest.mock import AsyncMock
from app.agents.risk_agent import benchmark_risks
from app.analysis.ratios import FinancialRatioCalculator
from app.core.progress import tracking, active, current, running
from app.core.llm_service import RoutedModel, settings
from app.services.groundedness import GroundednessService, BatchChecks


def test_decimal_boundary():
    for debt, count in [("1.99999", 0), ("2", 1), ("2.00001", 1)]:
        ratios = FinancialRatioCalculator().calculate_all({"total_debt":Decimal(debt),"total_equity":Decimal(1)})
        flags = benchmark_risks(ratios, [], "FY2024")
        assert len(flags) == count
        assert all(x["requires_human_review"] for x in flags)


@pytest.mark.asyncio
async def test_fallback(monkeypatch):
    from app.core.openrouter import OpenRouter
    import langchain_google_genai as gemini
    from langchain_core.messages import AIMessage
    for k,v in dict(llm_provider="openrouter", google_api_key="fake",gemini_fallback=True).items():
        monkeypatch.setattr(settings,k,v)
    monkeypatch.setattr(OpenRouter,"ainvoke",AsyncMock(side_effect=RuntimeError("empty")))
    backup = AsyncMock()
    backup.ainvoke.return_value = AIMessage(content="ok")
    monkeypatch.setattr(gemini,"ChatGoogleGenerativeAI",lambda **kwargs:backup)
    with tracking("test","job"), running("Risk Assessment"):
        assert (await RoutedModel().ainvoke("test")).content == "ok"
        assert current.get()["Risk Assessment"]["provider"] == "Gemini"
        assert ("other","job") not in active
    assert ("test","job") not in active
    monkeypatch.setattr(settings,"gemini_fallback",False)
    with pytest.raises(RuntimeError):
        await RoutedModel().ainvoke("test")
    assert backup.ainvoke.await_count == 1


@pytest.mark.asyncio
async def test_bounded_parallel_checks_and_bad_indices():
    import json
    peak = busy = 0
    async def invoke(prompt):
        nonlocal peak,busy
        busy += 1
        peak = max(busy,peak)
        await asyncio.sleep(.01)
        busy -= 1
        return BatchChecks(checks=[dict(index=c["index"], status="SUPPORTED", reasoning="checked")
            for c in json.loads(prompt.split(chr(10),1)[1])["claims"] if c["index"] != 24])
    agent = GroundednessService()
    agent.structured_llm = AsyncMock()
    agent.structured_llm.ainvoke.side_effect=invoke
    rows = [dict(finding_type="risk",claim_text=str(i),supporting_evidence=[dict(passage_text="test")]) for i in range(25)]
    results=await agent.verify_findings(rows)
    assert peak == 3 and agent.structured_llm.ainvoke.await_count == 5
    assert results[-1]["groundedness_status"] == "UNVERIFIED" and results[-1]["requires_human_review"]
    assert all(r["groundedness_status"] == "SUPPORTED" for r in results[:-1])
