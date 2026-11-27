from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DocumentInfo:
    document_id: str
    title: str
    directorate: str
    stage: str
    path: Path


@dataclass(frozen=True)
class DocumentChunk:
    id: str
    document_id: str
    document_title: str
    directorate: str
    stage: str
    section: str
    section_title: str
    text: str
    page_start: int
    page_end: int
    ordinal: int
    source_sha256: str
    conflict_group: str | None = None


@dataclass(frozen=True)
class ParsedDocument:
    info: DocumentInfo
    source_sha256: str
    chunks: tuple[DocumentChunk, ...]
