"""Connection, schema bootstrap and transactions for the runtime store."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from backend.storage.runtime_schema import DDL, MIGRATIONS, SCHEMA_VERSION


class RuntimeDatabase:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._initialized = False

    def _connect_raw(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def connect(self) -> sqlite3.Connection:
        """Соединение с гарантированной схемой (создаётся при первом вызове)."""
        if not self._initialized:
            self.ensure_schema()
            self._initialized = True
        return self._connect_raw()

    def ensure_schema(self) -> None:
        connection = self._connect_raw()
        try:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version == 0:
                connection.executescript(DDL)
                connection.commit()
                version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            while version < SCHEMA_VERSION:
                migration = MIGRATIONS.get(version)
                if migration is None:
                    raise RuntimeError(f"Нет миграции runtime.db с версии {version}")
                connection.executescript(migration)
                version += 1
                connection.execute(f"PRAGMA user_version = {version}")
                connection.commit()
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Версия схемы runtime.db {version} новее ожидаемой {SCHEMA_VERSION}"
                )
        finally:
            connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
