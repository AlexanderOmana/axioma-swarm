"""Pruebas de ARGO (Fase 2): parsing, E.164, brecha digital e ingesta."""

from __future__ import annotations

import json

import httpx
import pytest

from agents.argo_scraper import ArgoScraper, _lead_e164, parse_instructions
from core.security import InvalidPhoneError


def test_parse_instructions_sector_y_ciudad() -> None:
    sector, ciudad, zonas, pais = parse_instructions("dentistas en Caracas")
    assert sector == "dentista"
    assert ciudad == "caracas"
    assert zonas == []
    assert pais == "ve"


def test_parse_instructions_quita_muletillas() -> None:
    sector, ciudad, _, _ = parse_instructions(
        "buscar restaurantes sin web en Valencia"
    )
    assert "restaurante" in sector
    assert "buscar" not in sector and "web" not in sector
    assert ciudad == "valencia"


def test_parse_instructions_instruccion_rica_nexus() -> None:
    """Instrucciones con criterios, paréntesis y objetivos (estilo NEXUS)."""
    texto = (
        "Buscar empresas en Caracas (Chacao, Chacaíto, Terrazas del Ávila, "
        "Plaza Venezuela) de los sectores: barberías, restaurantes, farmacias. "
        "Criterios: tamaño pequeño-mediano, SIN página web detectable, "
        "Instagram con baja actividad. Extraer: nombre, teléfono, dirección. "
        "Objetivo: 20-30 prospectos. Guardar en BD como nuevos."
    )
    sector, ciudad, zonas, _ = parse_instructions(texto)
    assert ciudad == "caracas"
    for esperado in ("barberia", "restaurante", "farmacia"):
        assert esperado in sector
    assert "criterios" not in sector and "objetivo" not in sector
    # Los paréntesis con lista de lugares se interpretan como zonas.
    assert "chacao" in zonas


def test_parse_instructions_sin_ciudad_usa_default() -> None:
    _, ciudad, _, _ = parse_instructions("farmacias", default_city="Caracas")
    assert ciudad == "Caracas"


def test_parse_instructions_zonas_y_latam() -> None:
    texto = (
        "Tiendas de barberia y restaurantes sin web, tamaño pequeño, "
        "zonas: chacao, chacaito, terrazas de avila, plaza venezuela. "
        "En latinoamerica no solo venezuela."
    )
    sector, _ciudad, zonas, pais = parse_instructions(texto)
    assert "barberia" in sector and "restaurante" in sector
    assert pais == "latam"
    assert "chacao" in zonas and "plaza venezuela" in zonas


def test_parse_instructions_pais_explicito() -> None:
    _, ciudad, _, pais = parse_instructions("farmacias en medellin, colombia")
    assert pais == "co"
    assert "medellin" in ciudad


def test_lead_e164_formatos() -> None:
    assert _lead_e164("0412-123-4567") == "+584121234567"
    assert _lead_e164("+58 412 123 4567") == "+584121234567"
    assert _lead_e164("00584121234567") == "+584121234567"
    assert _lead_e164("584121234567") == "+584121234567"


def test_lead_e164_rechaza_ambiguos() -> None:
    with pytest.raises(InvalidPhoneError):
        _lead_e164("12345")
    with pytest.raises(InvalidPhoneError):
        _lead_e164("0412")  # demasiado corto para ser E.164 venezolano
    # Un E.164 internacional explícito sí se acepta.
    assert _lead_e164("+1 555 123 4567") == "+15551234567"


def test_score_gap_rubrica() -> None:
    argo = ArgoScraper.__new__(ArgoScraper)  # método estático, sin memoria
    assert argo.score_gap(has_website=True, website_ok=True, has_instagram=False) == "bajo"
    assert argo.score_gap(has_website=True, website_ok=False, has_instagram=False) == "medio"
    assert argo.score_gap(has_website=False, website_ok=False, has_instagram=True) == "medio"
    assert argo.score_gap(has_website=False, website_ok=False, has_instagram=False) == "alto"


def _mock_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "nominatim" in host:
            return httpx.Response(
                200,
                json=[
                    {
                        "place_id": 1,
                        "osm_type": "N",
                        "osm_id": 101,
                        "lat": "10.48",
                        "lon": "-66.90",
                        "name": "Clinica Dental Sonrisa",
                        "class": "amenity",
                        "type": "dentist",
                        "display_name": "Clinica Dental Sonrisa, Caracas",
                        "extratags": {"phone": "0412-555-1234"},
                        "address": {"city": "Caracas", "country_code": "ve"},
                    },
                    {
                        "place_id": 2,
                        "osm_type": "N",
                        "osm_id": 102,
                        "lat": "10.49",
                        "lon": "-66.91",
                        "name": "Dentista Express",
                        "class": "amenity",
                        "type": "dentist",
                        "display_name": "Dentista Express, Caracas",
                        "extratags": {
                            "phone:mobile": "+58 416 777 8899",
                            "website": "https://dentista.example.com",
                            "contact:instagram": "dentistaexpress",
                        },
                        "address": {"city": "Caracas", "country_code": "ve"},
                    },
                    {
                        "place_id": 3,
                        "osm_type": "W",
                        "osm_id": 103,
                        "lat": "10.50",
                        "lon": "-66.92",
                        "name": "Consultorio Sin Telefono",
                        "class": "amenity",
                        "type": "clinic",
                        "display_name": "Consultorio Sin Telefono, Caracas",
                        "extratags": {},
                        "address": {"city": "Caracas", "country_code": "ve"},
                    },
                    {
                        "place_id": 4,
                        "osm_type": "N",
                        "osm_id": 104,
                        "lat": "10.51",
                        "lon": "-66.93",
                        "name": "Telefono Malo",
                        "class": "amenity",
                        "type": "dentist",
                        "display_name": "Telefono Malo, Caracas",
                        "extratags": {"phone": "123"},
                        "address": {"city": "Caracas", "country_code": "ve"},
                    },
                    {
                        "place_id": 5,
                        "osm_type": "W",
                        "osm_id": 105,
                        "lat": "10.52",
                        "lon": "-66.94",
                        "name": "Calle Falsa 123",
                        "class": "highway",
                        "type": "residential",
                        "display_name": "Calle Falsa 123, Caracas",
                        "extratags": {},
                        "address": {"road": "Calle Falsa"},
                    },
                    {
                        "place_id": 6,
                        "osm_type": "N",
                        "osm_id": 106,
                        "lat": "-17.39",
                        "lon": "-66.15",
                        "name": "Dentista Cochabamba",
                        "class": "amenity",
                        "type": "dentist",
                        "display_name": "Dentista Cochabamba, Bolivia",
                        "extratags": {"phone": "+591 70000000"},
                        "address": {"city": "Cochabamba", "country_code": "bo"},
                    },
                ],
            )
        if "dentista.example.com" in host:
            return httpx.Response(200, text="ok")
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_run_task_registra_prospectos(memory) -> None:
    argo = ArgoScraper(memory, client=httpx.Client(transport=_mock_transport()))
    task_id = memory.create_task(
        agent="argo",
        task_type="manual_request",
        payload={"instructions": "dentistas en caracas"},
    )
    resumen = argo.run_task(task_id)

    assert "2 registrados" in resumen
    task = memory.get_task(task_id)
    assert task["status"] == "done"
    assert json.loads(task["result_json"])["registered"] == 2

    prospectos = memory.list_prospects(limit=10)
    nombres = {p.business_name for p in prospectos}
    assert "Clinica Dental Sonrisa" in nombres
    assert "Dentista Express" in nombres
    assert "Consultorio Sin Telefono" not in nombres  # sin teléfono
    assert "Calle Falsa 123" not in nombres  # no es POI

    sonrisas = next(p for p in prospectos if p.business_name == "Clinica Dental Sonrisa")
    assert sonrisas.phone_e164 == "+584125551234"
    assert sonrisas.source == "argo_osm"
    assert sonrisas.digital_gap == "alto"
    assert sonrisas.whatsapp_opt_in is False  # ARGO nunca da opt-in

    express = next(p for p in prospectos if p.business_name == "Dentista Express")
    assert express.digital_gap == "bajo"
    assert express.website == "https://dentista.example.com"


def test_run_task_falla_con_instruccion_vacia(memory) -> None:
    argo = ArgoScraper(memory, client=httpx.Client(transport=_mock_transport()))
    task_id = memory.create_task(
        agent="argo",
        task_type="manual_request",
        payload={"instructions": ""},
    )
    resumen = argo.run_task(task_id)
    assert "no pudo completar" in resumen
    assert memory.get_task(task_id)["status"] == "failed"
