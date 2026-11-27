"""Печатает еженедельный отчёт (3.8): python -m scripts.weekly_report --days 7."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import Settings
from backend.report.weekly import weekly_report
from backend.storage.database import RuntimeDatabase


def main(argv: list[str] | None = None) -> int:
    settings = Settings.from_env()
    parser = argparse.ArgumentParser(description="Еженедельный отчёт руководителю")
    parser.add_argument("--db", default=str(settings.runtime_db))
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--real", action="store_true", help="Без плашки демо-данных")
    args = parser.parse_args(argv)
    print(weekly_report(RuntimeDatabase(args.db), days=args.days, demo=not args.real), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
