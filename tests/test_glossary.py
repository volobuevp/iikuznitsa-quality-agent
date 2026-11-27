"""Etapa 2.3 tests: glossary finds procedural abbreviations and never invents."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from backend.agent.glossary import augment_query, find_domain_terms
from backend.document.models import DocumentChunk, DocumentInfo, ParsedDocument
from backend.retrieval.regulations_repository import RegulationsRepository
from backend.retrieval.service import RetrievalService


def test_finds_known_abbreviations():
    terms = find_domain_terms("Кто такой РП и что говорит ТКП?")
    assert set(terms) == {"рп", "ткп"}


def test_unknown_text_yields_nothing():
    assert find_domain_terms("случайное слово без аббревиатур") == {}


def test_augment_appends_only_known_expansions():
    augmented = augment_query("кто такой РП")
    assert augmented == "кто такой РП руководитель проекта"
    assert augment_query("кто подписывает акт") is None


def _chunk(text: str) -> DocumentChunk:
    return DocumentChunk(
        id="a:1.1",
        document_id="a",
        document_title="Тестовый регламент",
        directorate="TD",
        stage="project",
        section="1.1",
        section_title="Формирование команды",
        text=text,
        page_start=3,
        page_end=3,
        ordinal=0,
        source_sha256="x" * 64,
    )


def _service(tmp_path: Path, text: str) -> RetrievalService:
    db = tmp_path / "regulations.db"
    parsed = ParsedDocument(
        info=DocumentInfo("a", "Тестовый регламент", "TD", "project", Path(".")),
        source_sha256="x" * 64,
        chunks=(_chunk(text),),
    )
    RegulationsRepository.rebuild(db, [parsed])
    return RetrievalService(db)


def test_abbreviation_alone_misses_then_glossary_hit(tmp_path: Path):
    query = "кто такой РП"
    expected_document = "Руководитель проекта формирует команду проекта и расчёт стоимости работ."
    service = _service(tmp_path, expected_document)

    assert service.search(query) == ()  # abbreviation alone does not match full words

    augmented = augment_query(query)
    assert augmented is not None
    hits = service.search(augmented)
    assert len(hits) == 1
    assert hits[0].chunk_id == "a:1.1"
    assert hits[0].text.startswith("Руководитель проекта")


def test_glossary_does_not_invent_answers(tmp_path: Path):
    """Glossary only expands queries — it must not fabricate text sources."""
    expected_document = "Смету создаёт руководитель проекта после подписания договора."
    service = _service(tmp_path, expected_document)
    augmented = augment_query("через сколько готовится расчёт ТКП") or "расчёт ТКП"
    assert service.search(augmented) == ()


def test_official_glossary_terms_are_covered():
    from backend.agent.glossary import DOMAIN_TERMS

    required = (
        "знп", "ртз", "гип", "па", "ксуп", "исуп", "опэ", "нмцк", "упд",
        "ап", "рсп", "пми", "пси", "ss", "tss", "sla", "nda", "rfi", "fte",
    )
    missing = [term for term in required if term not in DOMAIN_TERMS]
    assert not missing, f"в глоссарии нет официальных терминов: {missing}"


def test_glossary_expands_key_question():
    augmented = augment_query("Что нужно для ЗНП и кто такой ГИП?")
    assert augmented
    assert "заявка на пресейл" in augmented
    assert "главный инженер проекта" in augmented


def test_ambiguous_preposition_is_not_expanded():
    # "по" — предлог, а не «программное обеспечение»; расширять нельзя.
    assert find_domain_terms("по регламенту") == {}
