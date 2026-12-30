"""Answer common statement questions with verified rows and the project ratio engine."""
import re
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select

from app.analysis.ratios import FinancialRatioCalculator
from app.models.document import Document, DocumentStatus
from app.models.financial_data import FinancialDataRecord


RATIOS = {
    "debt_to_equity": r"debt (?:to )?equity|d e",
    "current_ratio": "current ratio",
    "quick_ratio": "quick ratio|acid test",
    "interest_coverage": "interest coverage|times interest earned",
    "net_profit_margin": "net (?:profit )?margin|profit margin",
    "gross_profit_margin": "gross (?:profit )?margin",
    "asset_turnover": "asset turnover",
    "equity_multiplier": "equity multiplier",
    "return_on_assets": "return on assets|roa",
    "return_on_equity": "return on equity|roe",
}
ALIASES = {
    "revenue": "sales|total revenue|turnover",
    "net_income": "net profit|profit after tax",
    "total_debt": "debt|borrowings",
    "total_equity": "equity|shareholders equity",
    "cash_and_equivalents": "cash|cash and cash equivalents",
    "operating_profit": "ebit",
    "capital_expenditure": "capex",
    "cost_of_goods_sold": "cogs",
}
# Benchmarks from the project's ratio table. These are screening criteria only.
SCREEN = {
    "debt_to_equity": ("<", Decimal("2.0")),
    "interest_coverage": (">", Decimal("3.0")),
    "current_ratio": (">", Decimal("1.5")),
    "quick_ratio": (">", Decimal("1.0")),
}


def normalize(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def matches(pattern, text):
    return bool(re.search(r"\b(?:" + pattern + r")\b", text))


def amount(value):
    return f"{value:,.4f}".rstrip("0").rstrip(".")


def row_source(record, passages):
    """Require both a row label and its exact number on one line of the cited passage."""
    labels = {normalize(record.field_name), normalize(record.source_row or "")} - {""}
    for source in passages:
        for line in source.passage_text.splitlines():
            separator = r"\s*[|\t;]\s*" if re.search(r"[|\t;]", line) else r","
            cells = re.split(separator, line)
            if len(cells) < 2 or normalize(cells[0]) not in labels:
                continue
            for cell in cells[1:]:
                raw = cell.strip(' "$₹€').replace(",", "")
                if re.fullmatch(r"\(\d+(?:\.\d+)?\)", raw):
                    raw = "-" + raw[1:-1]
                if re.fullmatch(r"-?\d+(?:\.\d+)?", raw) and Decimal(raw) == record.value:
                    return source
    return None


def answer_from_rows(question, records, citations):
    """Return (answer, passages) or None when the evidence cannot establish an answer."""
    q = normalize(question)
    if matches("forecast|predict|expected|growth|change|compare|why|trend|increase|decrease|next year", q):
        return None
    years = set(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", q))
    groups = defaultdict(list)
    for row in records:
        if years and not all(y in row.period_label for y in years):
            continue
        groups[(row.document_id, row.entity_name, row.period_label)].append(row)
    if len(groups) != 1:
        return None
    (doc_id, entity, period), rows = next(iter(groups.items()))
    if matches("q1|q2|q3|q4|quarter|monthly|last year|next year|last month|budget|projected|adjusted|average", q):
        return None
    passages = [c for c in citations if c.document_id == doc_id]
    values, sources, units = {}, {}, {}
    conflicts = set()
    for row in rows:
        key = row.field_name
        if key in values and (row.value != values[key] or row.unit != units[key]):
            conflicts.add(key)
        source = row_source(row, passages)
        if source is not None:
            values[key], sources[key], units[key] = row.value, source, row.unit
    for key in conflicts:
        values.pop(key, None)
    if not values:
        return None

    cited = []
    def refs(keys):
        numbers = []
        for key in keys:
            source = sources[key]
            if source not in cited:
                cited.append(source)
            number = cited.index(source) + 1
            if number not in numbers:
                numbers.append(number)
        return " ".join(f"[{i}]" for i in numbers)

    lines = []
    screen = matches(r"risks?|red flags?|financial health|liquidity concerns?", q)
    requested = [k for k, pattern in RATIOS.items() if matches(pattern, q)]
    if "gross_profit_margin" in requested and "net_profit_margin" in requested and "net" not in q.split():
        requested.remove("net_profit_margin")
    if screen or requested or matches("ratios", q):
        # The calculator accepts either EBIT or operating profit.
        inputs = dict(values)
        if "operating_profit" in inputs:
            inputs.setdefault("ebit", inputs["operating_profit"])
        results = FinancialRatioCalculator().calculate_all(inputs)
        keys = list(SCREEN) if screen else requested or list(RATIOS)
        for key in keys:
            result = results[key]
            deps = list(result.inputs)
            if "ebit" in deps and "ebit" not in values:
                deps[deps.index("ebit")] = "operating_profit"
            if "gross_profit" in deps and "gross_profit" not in values:
                deps = ["revenue", "cost_of_goods_sold"]
            if not result.is_valid or not deps or not all(d in values for d in deps):
                continue
            if len({units[d] for d in deps}) > 1:
                continue
            title = key.replace("_", " ").capitalize()
            if key == "debt_to_equity":
                title = "Debt-to-equity"
            value = f"{result.rounded(2):,.2f}" + ("%" if result.unit == "%" else "×")
            if screen:
                op, threshold = SCREEN[key]
                passes = result.value < threshold if op == "<" else result.value > threshold
                flag = "Meets benchmark" if passes else "Review"
                lines.append(f"{flag} · {title} is {value} (target {op} {threshold}×). {refs(deps)}")
            else:
                detail = ", ".join(f"{k.replace('_', ' ')} {amount(values[k])}" for k in deps)
                lines.append(f"{title}: {value} {refs(deps)}\n{result.formula}. Inputs: {detail}.")
    else:
        for key in values:
            pattern = key.replace("_", " ")
            if key in ALIASES:
                pattern += "|" + ALIASES[key]
            if matches(pattern, q):
                label = key.replace("_", " ").capitalize()
                lines.append(f"{label}: {amount(values[key])} {units[key]} {refs([key])}")
    if not lines:
        return None
    header = f"{entity} · {period}"
    if screen:
        header += "\nRisk screen using the project benchmarks for leverage, coverage and liquidity."
    return header + "\n\n" + "\n".join(lines), [
        source.model_copy(update={"citation_id": f"[{i}]"}) for i, source in enumerate(cited, 1)
    ]


async def statement_answer(db, owner_id, document_ids, question, citations):
    # Count eligible statements independently of vector ranking. Never merge files.
    stmt = (select(FinancialDataRecord)
            .join(Document, Document.id == FinancialDataRecord.document_id)
            .where(Document.owner_id == owner_id, Document.status == DocumentStatus.COMPLETED))
    if document_ids:
        stmt = stmt.where(Document.id.in_(document_ids))
    elif len(set((await db.execute(select(Document.id).where(
            Document.owner_id == owner_id, Document.status == DocumentStatus.COMPLETED
    ).limit(2))).scalars())) > 1:
        return None
    stmt = stmt.where(Document.id.in_({c.document_id for c in citations}))
    records = (await db.execute(stmt)).scalars().all()
    return answer_from_rows(question, records, citations)
