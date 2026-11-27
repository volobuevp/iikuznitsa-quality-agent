"""Builds minimal DOCX files for tests without external dependencies.

Only ``word/document.xml`` is required by the reader, so the factory writes
that single part into a zip archive. Helpers return XML fragments for
paragraphs (plain, bulleted, with a page break) and tables.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

DOCUMENT_TEMPLATE = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    "<w:body>{body}<w:sectPr/></w:body></w:document>"
)


def make_docx(directory: Path, name: str, body: str) -> Path:
    path = Path(directory) / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", DOCUMENT_TEMPLATE.format(body=body))
    return path


def p(text: str, *, bullet: bool = False, ilvl: int = 0) -> str:
    props = ""
    if bullet:
        props = (
            "<w:pPr><w:numPr>"
            f'<w:ilvl w:val="{ilvl}"/><w:numId w:val="1"/>'
            "</w:numPr></w:pPr>"
        )
    return f"<w:p>{props}<w:r><w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r></w:p>"


def p_split(text_before: str, text_after: str) -> str:
    """One paragraph whose run is broken by a rendered page break."""
    return (
        "<w:p><w:r>"
        f'<w:t xml:space="preserve">{escape(text_before)}</w:t>'
        "<w:lastRenderedPageBreak/>"
        f'<w:t xml:space="preserve">{escape(text_after)}</w:t>'
        "</w:r></w:p>"
    )


def table(rows: list[list[str]]) -> str:
    cells = []
    for row in rows:
        tcs = "".join(
            f"<w:tc><w:p><w:r><w:t xml:space=\"preserve\">{escape(cell)}</w:t></w:r></w:p></w:tc>"
            for cell in row
        )
        cells.append(f"<w:tr>{tcs}</w:tr>")
    return "<w:tbl>" + "".join(cells) + "</w:tbl>"


def p_leading_break(text: str) -> str:
    """Paragraph whose first element is a rendered page break (Word style)."""
    return (
        "<w:p><w:r><w:lastRenderedPageBreak/>"
        '<w:t xml:space="preserve">' + escape(text) + "</w:t></w:r></w:p>"
    )


def p_trailing_break(text: str) -> str:
    """Paragraph whose text ends with a rendered page break."""
    return (
        '<w:p><w:r><w:t xml:space="preserve">' + escape(text) + "</w:t>"
        "<w:lastRenderedPageBreak/></w:r></w:p>"
    )
