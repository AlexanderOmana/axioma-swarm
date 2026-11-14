"""Healthcheck para Docker: base de datos y esquema responden."""

from __future__ import annotations

import sys

from config.settings import Settings
from core.database import Database


def main() -> int:
    try:
        settings = Settings()
        result = Database(settings.database_path).ping()
        print(f"OK: {result['path']} (schema v{result['schema_version']})")
        return 0
    except Exception as exc:  # noqa: BLE001 - el healthcheck debe reportar cualquier fallo
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
