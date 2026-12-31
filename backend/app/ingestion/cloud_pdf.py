"""Isolate MuPDF from the web worker and preserve page-level citations."""
from dataclasses import asdict
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from app.ingestion.parsers.models import ParsedDocument, ParsedPage


class PdfProblem(ValueError):
    """Only fixed, user-facing messages are raised as PdfProblem."""


def _read(path):
    import pymupdf
    pages = []
    with pymupdf.open(path) as pdf:
        if pdf.needs_pass:
            raise PdfProblem("Password-protected PDF. Upload an unlocked copy.")
        if pdf.page_count > 200:
            raise PdfProblem("More than 200 pages. Split this PDF into smaller files.")
        if pdf.page_count <= 8:
            from app.ingestion.parsers.pdf_parser import parse_pdf
            return parse_pdf(path)
        size = 0
        for page in pdf:
            # Reading rows in visual order retains side-by-side amounts without
            # running the exhaustive vector-drawing table finder on every page.
            text = page.get_text("text", sort=True).strip().replace("\x00", "")
            if text:
                size += len(text)
                if size > 2_000_000:
                    raise PdfProblem("Too much extracted text. Split this PDF into smaller files.")
                pages.append(ParsedPage(page.number + 1, text))
        if not pages:
            raise PdfProblem("No readable text. Use a PDF with selectable text.")
        return ParsedDocument(pages, pdf.page_count, {"layout_rows": True})


def parse_cloud_pdf(path):
    # Run in a separate interpreter. MuPDF is not safe for concurrent threads.
    with TemporaryDirectory() as tmp:
        output = Path(tmp) / "pages.json"
        try:
            child = subprocess.run(
                [sys.executable, "-m", "app.ingestion.cloud_pdf", str(path), str(output)],
                timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            raise PdfProblem("PDF parsing exceeded 90 seconds. Split the report and retry.") from exc
        if child.returncode or not output.exists():
            raise PdfProblem("Could not read the PDF. Check the file or split it into smaller parts.")
        data = json.loads(output.read_text(encoding="utf-8"))
        if "error" in data:
            raise PdfProblem(data["error"])
        data["pages"] = [ParsedPage(**page) for page in data["pages"]]
        return ParsedDocument(**data)


def page_chunks(pages):
    """Adapt block length without truncating pages or dropping overflow."""
    from app.ingestion.cleaner import clean_text
    from app.ingestion.chunker import chunk_text
    cleaned = [(p.page_number, clean_text(p.text)) for p in pages]
    # Long reports get roughly one vector per page to limit remote calls.
    sizes = (5000, 6000) if sum(len(t) for _, t in cleaned) > 160_000 else (800, 1600, 3200, 5000, 6000)
    for size in sizes:
        chunks = []
        for number, text in cleaned:
            chunks.extend(chunk_text(text, chunk_size=size, page_number=number,
                                     start_index=len(chunks)))
            if len(chunks) > 200:
                break
        if len(chunks) <= 200:
            if not chunks:
                raise PdfProblem("No readable text. Use a PDF with selectable text.")
            if any(c.content_length > 8000 for c in chunks):
                raise PdfProblem("PDF contains oversized text runs. Export a text PDF and retry.")
            return chunks
    raise PdfProblem("Over 200 search blocks. Split the report into smaller PDFs.")


# Prefer statement pages for the existing bounded model prompt. Keep the
# original page order and all text for search, including narrative pages.
def statement_first(pages):
    pattern = re.compile(
        r"(?im)^\s*(?:consolidated\s+|standalone\s+)?(?:balance sheets?|"
        r"statements? of (?:financial position|operations|cash flows?|profit|income))\b"
    )
    def rank(page):
        match = pattern.search(page.text[:400])
        if not match:
            return 2
        return 0 if match.start() < 140 and "change" not in page.text[:400].lower() else 1
    return sorted(pages, key=rank)


async def statement_records(pages, normalizer, document_id, entity_name, period):
    """Read aligned columns only when a statement explicitly labels its years."""
    records = []
    for page in pages:
        header = page.text[:600]
        if not re.search(r"(?im)^\s*(?:standalone |consolidated )?(?:balance sheets?|statements? of (?:operations|income|cash flows?|financial position|profit))\b", header[:180]):
            continue
        columns = re.search(r"(?m)^[ \t]*(20\d{2}(?:[ \t]+20\d{2}){1,3})[ \t]*$", header)
        if not columns:
            continue
        years = columns[1].split()
        if period == "Unknown Period":
            period = "FY" + max(years)
        if period not in ["FY" + y for y in years]:
            continue
        column = years.index(period[2:])
        units = re.search(r"(?i)\bin\s+(thousands|millions|billions|crores|lakhs)\b", header[:columns.start()])
        pairs = []
        for line in page.text[columns.end():].splitlines():
            cells = re.split(r"\s{2,}", re.sub(r"[$€£₹]", " ", line).strip())
            if len(cells) != len(years) + 1 or not all(
                re.fullmatch(r"(?:-?[\d,]+(?:\.\d+)?|\([\d,.]+\s*\)|[-–—])", cell) for cell in cells[1:]
            ):
                continue
            label = cells[0].replace("’", "'")
            if re.search(r"(?i)per share|shares outstanding|margins?|percentage", label):
                continue
            pairs.append((label, cells[column + 1]))
        records.extend(await normalizer.extract_from_table(
            pairs, document_id, entity_name, period, source_page=page.page_number,
            unit_hint=units[1] if units else None,
        ))
    return records, period


if __name__ == "__main__":
    try:
        result = asdict(_read(sys.argv[1]))
    except PdfProblem as exc:
        result = {"error": str(exc)}
    except Exception:
        result = {"error": "Could not read the PDF. Check for damage or missing text."}
    Path(sys.argv[2]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
