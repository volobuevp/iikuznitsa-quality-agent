"""Builds ``regulations.db`` from a folder of DOCX regulations.

Local only: documents are parsed with the stdlib reader, nothing is sent to
any model or network service. Run from the ``quality-agent`` folder:

    python -m scripts.build_index --source ..\\Регламенты --db .runtime\\regulations.db

Directorate/stage metadata and section splitting are etapa 1.2 concerns; this
CLI indexes whatever ``parse_document()`` produces and reports per-document
chunk counts so the result can be checked before publishing an index.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import Settings
from backend.document.annotations import parse_document_annotated, resolve_document_profile
from backend.document.models import DocumentInfo
from backend.retrieval.regulations_repository import RegulationsRepository

_TRANSLIT = str.maketrans(
    {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
        "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
)


def slugify(name: str) -> str:
    slug = name.lower().translate(_TRANSLIT)
    parts = "".join(ch if ch.isalnum() else " " for ch in slug).split()
    return "_".join(parts)[:60] or "document"


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    settings = Settings.from_env()
    parser = argparse.ArgumentParser(description="Собрать индекс регламентов из DOCX (локально).")
    parser.add_argument("--source", required=True, help="Папка с файлами .docx")
    parser.add_argument("--db", default=str(settings.regulations_db), help="Путь к regulations.db")
    parser.add_argument(
        "--directorate",
        default="",
        help="Управление для всех документов (по умолчанию пусто, заполняет этап 1.2)",
    )
    parser.add_argument(
        "--stage",
        default="",
        help="Этап для всех документов (по умолчанию пусто, заполняет этап 1.2)",
    )
    parser.add_argument(
        "--corpus",
        choices=("real", "synthetic"),
        default="real",
        help="Тип корпуса: real (боевые регламенты) или synthetic (демо). "
        "Реальный корпус запрещено отправлять в публичное облако.",
    )
    parser.add_argument("--json", action="store_true", help="Вывести отчёт в JSON")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    source = Path(args.source)
    if not source.is_dir():
        print(f"Папка не найдена: {source}", file=sys.stderr)
        return 2
    files = sorted(source.glob("*.docx"))
    if not files:
        print(f"В папке нет .docx: {source}", file=sys.stderr)
        return 2

    parsed = []
    for path in files:
        file_directorate, file_stage = resolve_document_profile(path)
        info = DocumentInfo(
            document_id=slugify(path.stem),
            title=path.stem,
            directorate=args.directorate or file_directorate,
            stage=args.stage or file_stage,
            path=path,
        )
        parsed.append(parse_document_annotated(info))

    stats = RegulationsRepository.rebuild(args.db, parsed, corpus=args.corpus)
    report = {
        "db": str(stats.path),
        "documents": stats.documents,
        "chunks": stats.chunks,
        "chunks_by_document": stats.chunks_by_document,
        "sha256": {doc.info.document_id: doc.source_sha256 for doc in parsed},
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"Индекс: {stats.path}")
    for document_id, count in stats.chunks_by_document.items():
        print(f"  {document_id:44} {count:4} chunks")
    print(f"Документов: {stats.documents}, чанков: {stats.chunks}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
