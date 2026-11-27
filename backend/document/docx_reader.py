"""DOCX reader on the standard library only.

Reads ``word/document.xml`` in document order and yields:

* paragraphs (including bullet lists and nested section numbers like 1.2.3),
* tables (rows -> cells -> text),
* page numbers from ``<w:lastRenderedPageBreak>`` with explicit page breaks
  as a fallback,
* SHA256 of the source file for provenance.

``read_document()`` returns a ``RawDocument`` — a flat, ordered list of blocks
with page ranges; it is the seam for etapa 1.2 (metadata, long-section
splitting, conflict groups). ``parse_document()`` is the baseline assembler
that packs blocks into one ``DocumentChunk`` per numbered section so the
pipeline runs end to end; 1.2 may replace it on top of the same blocks.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from backend.document.models import DocumentChunk, DocumentInfo, ParsedDocument

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

DOCUMENT_XML = "word/document.xml"

# "1.", "1.2.", "1.2.3." at the start of a paragraph, then a space.
SECTION_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?[\s\xa0]+(?=\S)(.*)$")

_WRAPPERS = {W + "sdt", W + "sdtContent", W + "ins", W + "del"}


@dataclass(frozen=True)
class RawBlock:
    kind: str  # "paragraph" | "table"
    text: str
    page: int
    page_end: int
    list_level: int | None = None


@dataclass(frozen=True)
class RawDocument:
    path: Path
    sha256: str
    blocks: tuple[RawBlock, ...]
    pages: int = 1


@dataclass(frozen=True)
class Section:
    number: str  # "" for the preamble before the first numbered paragraph
    level: int  # 1 for "1.", 2 for "1.1.", ...
    title: str  # text of the numbering paragraph itself
    text: str  # paragraph text + attached continuation paragraphs and tables
    page_start: int
    page_end: int


def read_document(path: str | Path) -> RawDocument:
    path = Path(path)
    with zipfile.ZipFile(path) as archive:
        xml_bytes = archive.read(DOCUMENT_XML)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    body = ET.fromstring(xml_bytes).find(W + "body")
    if body is None:
        return RawDocument(path=path, sha256=digest, blocks=())

    blocks: list[RawBlock] = []
    page = 1
    for element in _iter_body_elements(body):
        if element.tag == W + "p":
            text, breaks, lead, tail = _paragraph(element)
            list_level = _list_level(element)
            if text.strip():
                # Перерыв перед первым словом означает: весь абзац — уже
                # на следующей странице (Word ставит LBP первым в абзаце).
                start = page + lead
                end = max(start, page + tail)
                blocks.append(RawBlock("paragraph", text, start, end, list_level))
            page += breaks
        elif element.tag == W + "tbl":
            text, breaks = _table(element)
            if text.strip():
                blocks.append(RawBlock("table", text, page, page + breaks))
            page += breaks
    return RawDocument(path=path, sha256=digest, blocks=tuple(blocks), pages=page)


def iter_sections(raw: RawDocument) -> tuple[Section, ...]:
    """Groups blocks by literal section numbers; nested numbers are kept."""
    sections: list[Section] = []
    current: dict[str, object] | None = None
    preamble: list[RawBlock] = []

    def close() -> None:
        nonlocal current
        if current is None:
            return
        parts: list[str] = current["parts"]  # type: ignore[assignment]
        pages = current["pages"]  # type: ignore[assignment]
        sections.append(
            Section(
                number=current["number"],  # type: ignore[arg-type]
                level=current["level"],  # type: ignore[arg-type]
                title=current["title"],  # type: ignore[arg-type]
                text="\n".join(parts),
                page_start=min(pages),  # type: ignore[arg-type]
                page_end=max(pages),  # type: ignore[arg-type]
            )
        )
        current = None

    for block in raw.blocks:
        number = _section_number(block)
        if number is not None:
            close()
            current = {
                "number": number,
                "level": number.count(".") + 1,
                "title": block.text.strip(),
                "parts": [block.text],
                "pages": [block.page, block.page_end],
            }
            continue
        if current is None:
            preamble.append(block)
            continue
        current["parts"].append(block.text)  # type: ignore[union-attr]
        current["pages"].extend((block.page, block.page_end))  # type: ignore[union-attr]

    close()
    if preamble:
        text = "\n".join(b.text for b in preamble)
        pages = [p for b in preamble for p in (b.page, b.page_end)]
        sections.insert(
            0,
            Section("", 0, "Предисловие", text, min(pages), max(pages)),
        )
    return tuple(sections)


def parse_document(info: DocumentInfo) -> ParsedDocument:
    """Baseline: one chunk per numbered section, page ranges preserved.

    Long-section splitting and metadata land in etapa 1.2 on top of
    ``read_document()`` / ``iter_sections()`` without changing this contract.
    """
    raw = read_document(info.path)
    chunks: list[DocumentChunk] = []
    seen: dict[str, int] = {}
    for ordinal, section in enumerate(iter_sections(raw)):
        if not section.text.strip():
            continue
        key = section.number or "intro"
        seen[key] = seen.get(key, 0) + 1
        suffix = "" if seen[key] == 1 else f"#{seen[key]}"
        chunks.append(
            DocumentChunk(
                id=f"{info.document_id}:{key}{suffix}",
                document_id=info.document_id,
                document_title=info.title,
                directorate=info.directorate,
                stage=info.stage,
                section=section.number,
                section_title=_short_title(section.title),
                text=section.text,
                page_start=section.page_start,
                page_end=section.page_end,
                ordinal=ordinal,
                source_sha256=raw.sha256,
            )
        )
    return ParsedDocument(info=info, source_sha256=raw.sha256, chunks=tuple(chunks))


def _short_title(text: str, limit: int = 200) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _section_number(block: RawBlock) -> str | None:
    if block.kind != "paragraph" or block.list_level is not None:
        return None
    match = SECTION_RE.match(block.text.strip())
    if not match:
        return None
    number, rest = match.group(1), match.group(2)
    parts = number.split(".")
    if len(parts) > 6:
        return None
    for part in parts:
        if len(part) > 3:
            return None  # "2026 год" is a year, not a section
        if len(part) > 1 and part.startswith("0"):
            return None  # "000 руб." style
    if len(parts) == 1 and int(number) > 99:
        return None
    if rest.startswith("0"):
        return None  # "100 000 руб." — the number is a quantity
    return number


def _iter_body_elements(parent):
    """Yields paragraphs/tables in order, unwrapping content controls."""
    for element in parent:
        if element.tag in (W + "p", W + "tbl"):
            yield element
        elif element.tag in _WRAPPERS:
            yield from _iter_body_elements(element)


def _paragraph(paragraph) -> tuple[str, int, int, int]:
    """Returns (text, all breaks, breaks before first text, break index of last text)."""
    breaks = 0
    parts: list[str] = []
    first_break: int | None = None
    last_break = 0

    def push(piece: str) -> None:
        nonlocal first_break, last_break
        if piece.strip():
            if first_break is None:
                first_break = breaks
            last_break = breaks
        parts.append(piece)

    def runs(element) -> None:
        nonlocal breaks
        for child in element:
            tag = child.tag
            if tag == W + "lastRenderedPageBreak":
                breaks += 1
            elif tag == W + "r":
                for piece in child:
                    if piece.tag == W + "lastRenderedPageBreak":
                        breaks += 1
                    elif piece.tag == W + "t":
                        push(piece.text or "")
                    elif piece.tag == W + "tab":
                        push("\t")
                    elif piece.tag == W + "br":
                        if piece.get(W + "type") == "page":
                            breaks += 1
                        push("\n")
                    elif piece.tag == W + "noBreakHyphen":
                        push("-")
            elif tag in _WRAPPERS or tag in (W + "hyperlink", W + "smartTag", W + "fldSimple"):
                runs(child)

    runs(paragraph)
    return "".join(parts), breaks, (first_break or 0), last_break


def _table(table) -> tuple[str, int]:
    """Returns (row-joined text, page breaks inside the table)."""
    breaks = 0
    rows: list[str] = []

    def walk(element) -> None:
        nonlocal breaks
        for child in element:
            if child.tag == W + "lastRenderedPageBreak":
                breaks += 1
            elif child.tag == W + "tbl":
                text = _table(child)[0]
                if text:
                    rows.append(text)
            elif child.tag in _WRAPPERS:
                walk(child)

    for row in table:
        if row.tag in _WRAPPERS:
            walk(row)
            continue
        if row.tag != W + "tr":
            continue
        cells: list[str] = []
        for cell in row:
            if cell.tag in _WRAPPERS:
                walk(cell)
                continue
            if cell.tag == W + "tc":
                cells.append(_cell_text(cell))
        cells = [c for c in cells if c]
        if cells:
            rows.append(" | ".join(cells))
    return "\n".join(rows), breaks


def _cell_text(cell) -> str:
    paragraphs: list[str] = []
    for element in cell:
        if element.tag == W + "p":
            text = _paragraph(element)[0]
            if text.strip():
                paragraphs.append(text.strip())
        elif element.tag == W + "tbl":
            text, _ = _table(element)
            if text.strip():
                paragraphs.append(text.strip())
    return " ".join(paragraphs)


def _list_level(paragraph) -> int | None:
    num_pr = paragraph.find(W + "pPr/" + W + "numPr")
    if num_pr is None:
        return None
    ilvl = num_pr.find(W + "ilvl")
    try:
        return int(ilvl.get(W + "val")) if ilvl is not None else 0
    except (TypeError, ValueError):
        return 0
