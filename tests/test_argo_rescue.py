"""Pruebas del rescate de leads crudos (búsqueda web → teléfono/IG)."""

from __future__ import annotations

import httpx
import pytest

from agents.argo_rescue import _extract_contacts, rescue_raw_leads
from core.memory import MemoryStore


def test_extract_contacts_telefono_e_instagram() -> None:
    html = """
    <a class="result__a" href="https://x.com/1">Barbería Hollywood</a>
    <div class="result__snippet">Tel: +58 412-555-1234 — síguenos en
    https://instagram.com/barberiahollywood</div>
    """
    phones, igs = _extract_contacts(html)
    assert any("412" in p for p in phones)
    assert "barberiahollywood" in igs


def test_extract_contacts_sin_contacto() -> None:
    phones, igs = _extract_contacts("<div>solo texto sin datos</div>")
    assert phones == []
    assert igs == []


def test_extract_contacts_ig_perfil_invalido() -> None:
    html = '<a href="https://instagram.com/p/ABC123">post</a>'
    _, igs = _extract_contacts(html)
    assert "p" not in igs


@pytest.fixture()
def memory(tmp_path):
    from core.database import Database

    store = MemoryStore(Database(tmp_path / "rescue.db"))
    store.initialize()
    store.save_raw_lead(
        name="Barbería Hollywood",
        sector="barberia",
        city="Caracas",
        zone="Chacao",
        lat=10.49,
        lon=-66.84,
        source_ref="osm:node/1",
    )
    yield store


def _ddg_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        text="""
        <a class="result__a" href="https://directorio.com/hollywood">
        Barbería Hollywood Chacao</a>
        <div class="result__snippet">
        Llámanos al 0424-555-9876 o escríbenos.
        Instagram: https://instagram.com/hollywood.ve
        </div>
        """,
    )


def test_rescue_promueve_con_telefono(memory, monkeypatch) -> None:
    transport = httpx.MockTransport(_ddg_handler)
    client = httpx.Client(transport=transport)
    reporte = rescue_raw_leads(memory, limit=5, client=client, delay=0)
    assert reporte.promoted == 1
    assert memory.count_raw_leads() == 0
    prospecto = memory.find_prospect("+584245559876")
    assert prospecto is not None
    assert prospecto.instagram == "https://instagram.com/hollywood.ve"
    assert prospecto.source == "argo_rescue"


def test_rescue_sin_contacto_deja_crudo(memory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>nada útil</html>")

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    reporte = rescue_raw_leads(memory, limit=5, client=client, delay=0)
    assert reporte.promoted == 0
    assert reporte.still_raw == 1
    assert memory.count_raw_leads() == 1


def test_rescue_sin_leads_devuelve_vacio(memory) -> None:
    memory.delete_raw_lead(1)
    reporte = rescue_raw_leads(memory, client=httpx.Client())
    assert reporte.attempted == 0
    assert reporte.promoted == 0
