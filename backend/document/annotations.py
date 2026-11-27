"""Etapa 1.2 (GLM): metadata, long-section splitting, conflict groups.

Builds on the reader seam: ``read_document()`` blocks are grouped into
sections, long sections are split on paragraph boundaries (each part keeps
its own page range), every chunk carries directorate/stage resolved from the
file name and a ``conflict_group`` tag for known ДБРЦТ contradictions.

``parse_document_annotated()`` is a drop-in replacement for the baseline
``parse_document()``: same contract, richer chunks. The reader's private
``_section_number`` is reused deliberately — blocks are the documented seam
for this file.

The conflict register is data, not behaviour: the orchestrator (etapa 3.3)
must present both norms and escalate, never auto-pick one.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from backend.document.docx_reader import (
    RawBlock,
    RawDocument,
    _section_number,
    read_document,
)
from backend.document.models import DocumentChunk, DocumentInfo, ParsedDocument

DIRECTORATE_TD = "TD"
DIRECTORATE_DBRCT = "DBRCT"
DIRECTORATE_IB = "IB"

# Long-section threshold: above this a section is split so BM25 hits land on
# narrower, better-scoped chunks (max real section today is ~3.1k chars in ТД).
SECTION_CHAR_LIMIT = 1200

# Keyword rules over the lower-cased file name. Order matters; a rule fires
# only when ALL its keywords are present. Unknown names -> ("", "") so
# synthetic test docs do not get wrong metadata.
PROFILE_RULES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("дбрцт",), DIRECTORATE_DBRCT, "project"),
    (("тех дирекц",), DIRECTORATE_TD, "project"),
    (("пресейл", "иб"), DIRECTORATE_IB, "presale"),
    (("проектн", "иб"), DIRECTORATE_IB, "project"),
)


def resolve_document_profile(path: str | Path) -> tuple[str, str]:
    """Returns (directorate, stage) encoded in the file name, or ("", "")."""
    name = Path(path).name.lower()
    for keywords, directorate, stage in PROFILE_RULES:
        if all(k in name for k in keywords):
            return directorate, stage
    return "", ""


@dataclass(frozen=True)
class ConflictGroup:
    group_id: str
    directorate: str
    sections: tuple[str, ...]
    topic: str
    note: str


CONFLICT_GROUPS: tuple[ConflictGroup, ...] = (
    ConflictGroup(
        group_id="DBRCT:start-without-contract-8.4-vs-8.5-8.7",
        directorate=DIRECTORATE_DBRCT,
        sections=("8.4", "8.5", "8.6", "8.7"),
        topic="Старт работ без подписанного договора",
        note=(
            "8.4: запрет работ без договора, исключение — гарантийное письмо "
            "+ согласование Директора направления. 8.5–8.7: путь через "
            "Владельца бюджета и плановую дату подписания. Нормы различаются "
            "условиями исключения — предъявить обе, решение за экспертом."
        ),
    ),
    ConflictGroup(
        group_id="DBRCT:project-creation-10.1-vs-10.2.1",
        directorate=DIRECTORATE_DBRCT,
        sections=("10.1", "10.2.1"),
        topic="Момент создания проекта в системе управления проектами",
        note=(
            "10.1: создать проект в течение 1 рабочего дня после договора "
            "(или исключения 8.4). 10.2.1: создать проект после согласования "
            "сметы. Нормы различают триггер — предъявить обе, решение за "
            "экспертом."
        ),
    ),
)

_CONFLICT_INDEX: dict[tuple[str, str], ConflictGroup] = {
    (group.directorate, section): group
    for group in CONFLICT_GROUPS
    for section in group.sections
}


def match_conflict_group(directorate: str, section: str) -> ConflictGroup | None:
    """The known contradiction for this directorate and section, if any."""
    if not section:
        return None
    return _CONFLICT_INDEX.get((directorate, section))


@dataclass(frozen=True)
class _Span:
    number: str
    title: str
    blocks: tuple[RawBlock, ...]


def _group_spans(raw: RawDocument) -> tuple[_Span, ...]:
    """Orders blocks into sections (preamble number=''), tables attached."""
    spans: list[_Span] = []
    number = ""
    title = "Предисловие"
    parts: list[RawBlock] = []

    def close() -> None:
        if parts:
            spans.append(_Span(number=number, title=title, blocks=tuple(parts)))
            parts.clear()

    for block in raw.blocks:
        block_number = _section_number(block)
        if block_number is not None:
            close()
            number = block_number
            title = block.text.strip()
        parts.append(block)
    close()
    return tuple(spans)


def _split_long_blocks(blocks: tuple[RawBlock, ...]) -> tuple[tuple[RawBlock, ...], ...]:
    """Greedy paragraph-boundary packing under SECTION_CHAR_LIMIT.

    A single table block is never split (rows would lose their meaning)
    even if it exceeds the limit on its own.
    """
    if sum(len(block.text) for block in blocks) <= SECTION_CHAR_LIMIT:
        return (blocks,)
    parts: list[tuple[RawBlock, ...]] = []
    current: list[RawBlock] = []
    size = 0
    for block in blocks:
        current.append(block)
        size += len(block.text)
        if size >= SECTION_CHAR_LIMIT:
            parts.append(tuple(current))
            current.clear()
            size = 0
    if current:
        parts.append(tuple(current))
    return tuple(parts)


def parse_document_annotated(info: DocumentInfo) -> ParsedDocument:
    raw = read_document(info.path)
    chunks: list[DocumentChunk] = []
    ordinal = 0
    seen: dict[str, int] = {}
    for span in _group_spans(raw):
        group = match_conflict_group(info.directorate, span.number)
        base_key = f"{info.document_id}:{span.number or 'intro'}"
        seen[base_key] = seen.get(base_key, 0) + 1
        dup_suffix = "" if seen[base_key] == 1 else f"#{seen[base_key]}"
        parts = _split_long_blocks(span.blocks)
        for part_number, blocks in enumerate(parts, start=1):
            part_suffix = "" if part_number == 1 else f"#p{part_number}"
            text = "\n".join(block.text for block in blocks)
            if not text.strip():
                continue
            chunks.append(
                DocumentChunk(
                    id=f"{base_key}{dup_suffix}{part_suffix}",
                    document_id=info.document_id,
                    document_title=info.title,
                    directorate=info.directorate,
                    stage=info.stage,
                    section=span.number,
                    section_title=_short_title(span.title),
                    text=text,
                    page_start=min(block.page for block in blocks),
                    page_end=max(block.page_end for block in blocks),
                    ordinal=ordinal,
                    source_sha256=raw.sha256,
                    conflict_group=group.group_id if group else None,
                )
            )
            ordinal += 1
    return ParsedDocument(info=info, source_sha256=raw.sha256, chunks=tuple(chunks))


def _short_title(text: str, limit: int = 200) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
