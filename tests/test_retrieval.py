from __future__ import annotations

from pathlib import Path

import pytest

from backend.document.docx_reader import parse_document
from backend.document.models import DocumentInfo
from backend.retrieval.regulations_repository import RegulationsRepository
from backend.retrieval.search import SearchFilters
from backend.retrieval.service import RetrievalService
from backend.retrieval.text_normalization import build_match_query, normalize_text, tokenize
from tests import docx_factory as f


def _doc(tmp_path: Path, name: str, body: str, document_id: str, directorate: str, stage: str):
    path = f.make_docx(tmp_path, f"{name}.docx", body)
    return parse_document(DocumentInfo(document_id, name, directorate, stage, path))


@pytest.fixture()
def service(tmp_path: Path) -> RetrievalService:
    db = tmp_path / "regulations.db"
    docs = [
        _doc(
            tmp_path,
            "td",
            f.p("1. Сроки")
            + f.p("1.1. Сроки расчёта — пять дней")
            + f.p("1.2. Премия не предусмотрена"),
            "td",
            "TD",
            "project",
        ),
        _doc(
            tmp_path,
            "ib",
            f.p("1. Пресейл")
            + f.p("1.1. Премия выплачивается по итогам года")
            + f.p("1.2. Лицензия переносится после согласования"),
            "ib",
            "IB",
            "presale",
        ),
    ]
    RegulationsRepository.rebuild(db, docs)
    return RetrievalService(db)


def test_normalize_and_tokens() -> None:
    assert normalize_text("  Расчёт — «ТКП» № 5!") == "расчет ткп номер 5"
    assert tokenize("п. 8.4 расчёт") == ["пункт", "8", "4", "расчет"]
    assert build_match_query(["сроки", "расчет"]) == '"сроки"* AND "расчет"*'
    assert build_match_query([], operator="OR") is None


def test_and_pass_finds_single_chunk(service: RetrievalService) -> None:
    hits = service.search("сроки расчет")
    assert [h.chunk_id for h in hits] == ["td:1.1"]
    assert hits[0].match_mode == "and"
    assert hits[0].page_start == hits[0].page_end == 1
    assert hits[0].document_title == "td"
    assert hits[0].directorate == "TD"


def test_or_fallback_when_no_chunk_has_all_terms(service: RetrievalService) -> None:
    hits = service.search("премия лицензия")
    assert hits[0].match_mode == "or"
    assert {h.chunk_id for h in hits} == {"td:1.2", "ib:1.1", "ib:1.2"}


def test_yo_is_folded_in_both_directions(service: RetrievalService) -> None:
    assert [h.chunk_id for h in service.search("расчет")] == ["td:1.1"]
    assert [h.chunk_id for h in service.search("расчёт")] == ["td:1.1"]


def test_prefix_matches_word_forms(service: RetrievalService) -> None:
    # "расч" matches "расчёта" but not the section-1 title "Сроки".
    assert [h.chunk_id for h in service.search("расч")] == ["td:1.1"]


def test_filters_by_directorate_and_stage(service: RetrievalService) -> None:
    ib = service.search("премия", filters=SearchFilters(directorate="IB"))
    assert [h.chunk_id for h in ib] == ["ib:1.1"]
    stage = service.search("лицензия", filters=SearchFilters(stage="presale"))
    assert [h.chunk_id for h in stage] == ["ib:1.2"]
    none = service.search("премия", filters=SearchFilters(directorate="DBRCT"))
    assert none == ()


def test_ranking_is_deterministic(service: RetrievalService) -> None:
    first = [h.chunk_id for h in service.search("премия лицензия")]
    second = [h.chunk_id for h in service.search("премия лицензия")]
    assert first == second


@pytest.mark.parametrize("query", ["", "   ", "!!!", "«»", '" OR *', "AND OR NEAR"])
def test_empty_and_malformed_queries_return_nothing(service: RetrievalService, query: str) -> None:
    assert service.search(query) == ()


def test_quote_injection_stays_literal(service: RetrievalService) -> None:
    hits = service.search('сроки" OR "премия')
    assert all(h.match_mode in {"and", "or"} for h in hits)
    assert {h.chunk_id for h in hits} <= {"td:1", "td:1.1", "td:1.2", "ib:1.1"}


def test_limit_is_respected(service: RetrievalService) -> None:
    assert len(service.search("премия лицензия", limit=1)) == 1
