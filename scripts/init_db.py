"""Inicializa el esquema SQLite y asimila la identidad del propietario."""

from __future__ import annotations

from config.settings import Settings
from core.database import Database
from core.identity import owner_identity_from_settings
from core.logging import configure_logging
from core.memory import MemoryStore


def main() -> int:
    settings = Settings()
    configure_logging(settings)
    memory = MemoryStore(Database(settings.database_path))
    memory.initialize()
    identity = owner_identity_from_settings(settings)
    memory.seed_identity(identity, overwrite=True)
    stored = memory.get_identity()
    if stored is None:
        print("ERROR: no se pudo guardar la identidad")
        return 1
    print(f"Base de datos: {settings.database_path}")
    print(f"Identidad asimilada: {stored.full_name}")
    print(f"Rol: {stored.role}")
    print("Esquema y vista de seguridad: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
