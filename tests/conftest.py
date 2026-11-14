"""Fixtures compartidas de Fase 1."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.database import Database
from core.memory import MemoryStore
from core.models import OwnerIdentity


@pytest.fixture
def memory(tmp_path: Path) -> MemoryStore:
    store = MemoryStore(Database(tmp_path / "test.db"))
    store.initialize()
    store.seed_identity(
        OwnerIdentity(
            full_name="Alexander Omaña",
            role="CTO",
            company="Axioma-EMET Holding",
            location="Caracas",
            email="owner@example.invalid",
            phone="+584140000000",
            website="",
            bio="Pruebas",
            skills=("IA", "Python"),
            services=("desarrollo web",),
        )
    )
    return store


@pytest.fixture
def prospect(memory: MemoryStore):
    return memory.register_prospect(
        business_name="Negocio Demo",
        phone="+584120000001",
        contact_name="Contacto Demo",
        sector="Retail",
        city="Caracas",
        source="test",
    )
