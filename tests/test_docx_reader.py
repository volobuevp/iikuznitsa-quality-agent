from __future__ import annotations

from pathlib import Path

from backend.document.docx_reader import iter_sections, parse_document, read_document
from backend.document.models import DocumentInfo
from tests import docx_factory as f


def _info(path: Path) -> DocumentInfo:
    return DocumentInfo("reg", path.stem, "ТД", "проект", path)


def test_nested_sections_and_bullets(tmp_path: Path) -> None:
    body = "".join(
        [
            f.p("Регламент о проектах"),
            f.p("1. Глава первая"),
            f.p("1.1. Пункт первый"),
            f.p("вступление к пункту"),
            f.p("1.1.1. Подпункт"),
            f.p("маркер один", bullet=True),
            f.p("маркер два", bullet=True),
            f.p("1.2. Пункт второй"),
            f.p("2. Глава вторая"),
        ]
    )
    path = f.make_docx(tmp_path, "nested.docx", body)
    sections = iter_sections(read_document(path))

    numbers = [s.number for s in sections]
    assert numbers == ["", "1", "1.1", "1.1.1", "1.2", "2"]
    levels = {s.number: s.level for s in sections}
    assert levels["1.1.1"] == 3
    sub = next(s for s in sections if s.number == "1.1.1")
    assert "маркер один" in sub.text and "маркер два" in sub.text
    assert sub.text.splitlines()[0].startswith("1.1.1.")
    assert sections[0].title == "Предисловие"


def test_table_is_joined_and_attached_to_section(tmp_path: Path) -> None:
    body = "".join(
        [
            f.p("1. Общее"),
            f.p("1.1. Данные о документах:"),
            f.table([["Обязательно", "При наличии"], ["ТКП", "Описание системы"]]),
            f.p("1.2. Далее"),
        ]
    )
    path = f.make_docx(tmp_path, "table.docx", body)
    sections = iter_sections(read_document(path))
    section = next(s for s in sections if s.number == "1.1")

    assert "Обязательно | При наличии" in section.text
    assert "ТКП | Описание системы" in section.text


def test_paragraph_spanning_two_pages(tmp_path: Path) -> None:
    body = "".join(
        [
            f.p("1. Первая страница"),
            f.p_split("начало абзаца ", " и продолжение на второй"),
            f.p("2. Уже вторая страница"),
        ]
    )
    path = f.make_docx(tmp_path, "pages.docx", body)
    parsed = parse_document(_info(path))
    by_section = {chunk.section: chunk for chunk in parsed.chunks}

    first = by_section["1"]
    assert (first.page_start, first.page_end) == (1, 2)
    assert "начало абзаца" in first.text and "продолжение" in first.text
    second = by_section["2"]
    assert (second.page_start, second.page_end) == (2, 2)


def test_ids_are_stable_across_runs(tmp_path: Path) -> None:
    body = f.p("1. Глава") + f.p("1.1. Пункт") + f.p("1.1.1. Вложенный")
    path = f.make_docx(tmp_path, "stable.docx", body)

    first = parse_document(_info(path))
    second = parse_document(_info(path))

    assert [c.id for c in first.chunks] == [c.id for c in second.chunks]
    assert [c.text for c in first.chunks] == [c.text for c in second.chunks]
    assert first.source_sha256 == second.source_sha256
    assert first.chunks[0].id == "reg:1"
    assert first.chunks[2].id == "reg:1.1.1"


def test_year_like_paragraph_is_not_a_section(tmp_path: Path) -> None:
    body = f.p("1. Сроки") + f.p("2026 год — отчётный период.") + f.p("1.1. Уточнение")
    path = f.make_docx(tmp_path, "years.docx", body)
    sections = iter_sections(read_document(path))

    # "2026 год" must stay inside section 1 instead of becoming section "2026".
    assert [s.number for s in sections] == ["1", "1.1"]
    assert "2026 год" in sections[0].text


def test_leading_page_break_moves_paragraph_to_next_page(tmp_path: Path) -> None:
    body = (
        f.p("1. Первая страница")
        + f.p_leading_break("1.1. Весь абзац уже на второй")
        + f.p("1.2. Здесь тоже вторая")
    )
    path = f.make_docx(tmp_path, "leading.docx", body)
    by_section = {s.number: s for s in iter_sections(read_document(path))}

    assert (by_section["1"].page_start, by_section["1"].page_end) == (1, 1)
    assert (by_section["1.1"].page_start, by_section["1.1"].page_end) == (2, 2)
    assert (by_section["1.2"].page_start, by_section["1.2"].page_end) == (2, 2)


def test_trailing_break_does_not_extend_paragraph(tmp_path: Path) -> None:
    body = (
        f.p("1. Глава")
        + f.p_trailing_break("1.1. Текст заканчивается разрывом")
        + f.p("1.2. Следующая страница")
    )
    path = f.make_docx(tmp_path, "trailing.docx", body)
    by_section = {s.number: s for s in iter_sections(read_document(path))}

    assert (by_section["1.1"].page_start, by_section["1.1"].page_end) == (1, 1)
    assert (by_section["1.2"].page_start, by_section["1.2"].page_end) == (2, 2)
