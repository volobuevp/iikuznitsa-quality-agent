"""Печатает «Пульс качества» из runtime.db (Markdown или JSON).

    python -m scripts.quality_pulse --demo
    python -m scripts.quality_pulse --since 2026-09-28 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import Settings
from backend.report.quality_pulse import aggregate, to_dict, to_markdown
from backend.storage.database import RuntimeDatabase


def main(argv: list[str] | None = None) -> int:
    settings = Settings.from_env()
    parser = argparse.ArgumentParser(description="Пульс качества из runtime.db")
    parser.add_argument("--db", default=str(settings.runtime_db))
    parser.add_argument("--since", default=None, help="ISO-дата, только более новые записи")
    parser.add_argument("--demo", action="store_true", help="Добавить плашку демонстрационных данных")
    parser.add_argument("--json", action="store_true", help="Вывести JSON вместо Markdown")
    args = parser.parse_args(argv)

    database = RuntimeDatabase(args.db)
    report = aggregate(database, since=args.since, demo=args.demo)
    if args.json:
        print(json.dumps(to_dict(report), ensure_ascii=False, indent=2))
    else:
        print(to_markdown(report), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
