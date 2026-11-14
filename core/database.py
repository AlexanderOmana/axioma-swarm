"""Conexión SQLite de bajo nivel."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Database:
    """Cada operación abre una conexión corta; WAL permite lecturas concurrentes."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).expanduser().resolve()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        with self.connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(schema)

    def ping(self) -> dict[str, object]:
        """Comprueba fichero, tabla de identidad y vista de seguridad."""
        with self.connection() as connection:
            connection.execute("SELECT 1").fetchone()
            tables = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                )
            }
            required = {"owner_profile", "prospects", "v_whatsapp_authorized"}
            missing = sorted(required - tables)
            if missing:
                raise RuntimeError(f"Esquema incompleto; faltan: {', '.join(missing)}")
            return {"ok": True, "path": str(self.path), "schema_version": 1}
