"""Pruebas de LUMIN (Fase 3): auditoría pasiva de webs."""

from __future__ import annotations

import pytest

from agents.lumin_auditor import LuminAuditor, SiteAuditResult
from core.database import Database
from core.memory import MemoryStore


# ------------------------------------------------------------------
# Detección de dominio secuestrado
# ------------------------------------------------------------------
def test_dominio_secuestrado_por_redirect() -> None:
    """dentalesmedellin.com → underbellyjax.com son dominios distintos."""
    from agents.lumin_auditor import _domain

    assert _domain("https://www.dentalesmedellin.com/") == "dentalesmedellin.com"
    assert _domain("https://www.underbellyjax.com/") == "underbellyjax.com"
    assert _domain("dentalesmedellin.com") == "dentalesmedellin.com"


# ------------------------------------------------------------------
# Relevancia de contenido
# ------------------------------------------------------------------
def test_relevance_detecta_web_propia() -> None:
    from agents.lumin_auditor import _relevance

    score = _relevance(
        "Panadería La Crocantina",
        "bakery",
        "La Crocantina - Panadería artesanal en Caracas",
        "Somos una panadería artesanal. Pan recién hecho, tortas, "
        "galletas. Visítanos en Chacao.",
    )
    assert score >= 40


def test_relevance_detecta_web_ajena() -> None:
    from agents.lumin_auditor import _relevance

    score = _relevance(
        "Dentales Medellin",
        "dentist",
        "Underbelly - Jacksonville waterfront bar",
        "Best burgers and craft beer in Jacksonville. Live music "
        "nights and events.",
    )
    assert score == 0


# ------------------------------------------------------------------
# Score del resultado
# ------------------------------------------------------------------
def test_score_cae_con_sitio_caido() -> None:
    r = SiteAuditResult(url="https://x.com", error="timeout")
    assert r.score == 0


def test_score_cae_con_hijack() -> None:
    r = SiteAuditResult(
        url="https://x.com",
        http_status=200,
        hijacked=True,
        relevance_score=0,
        ssl_ok=True,
        mobile_ok=True,
        security_headers=["HSTS"],
    )
    assert r.score < 50


def test_score_alto_sitio_sano() -> None:
    r = SiteAuditResult(
        url="https://x.com",
        http_status=200,
        ssl_ok=True,
        mobile_ok=True,
        security_headers=["HSTS", "CSP", "X-Frame-Options"],
        relevance_score=60,
        response_ms=300,
    )
    assert r.score >= 70


# ------------------------------------------------------------------
# Integración con memoria
# ------------------------------------------------------------------
@pytest.fixture()
def memory(tmp_path):
    store = MemoryStore(Database(tmp_path / "lumin.db"))
    store.initialize()
    prospecto = store.register_prospect(
        business_name="Test Dental",
        phone="+584121112233",
        sector="dentist",
        city="Caracas",
        website="https://test-dental.example.com",
        source="test",
    )
    yield store, prospecto


def test_save_and_latest_audit(memory) -> None:
    store, prospecto = memory
    audit_id = store.save_site_audit(
        prospect_id=prospecto.id,
        url=prospecto.website,
        http_status=200,
        score=85,
        findings={"items": ["todo bien"]},
        ai_summary="Web funcional",
    )
    assert audit_id > 0
    latest = store.latest_audit(prospecto.id)
    assert latest is not None
    assert latest["score"] == 85
    assert latest["findings"]["items"] == ["todo bien"]


def test_audit_prospect_sin_web_devuelve_none(memory) -> None:
    store, _ = memory
    sin_web = store.register_prospect(
        business_name="Sin Web SRL",
        phone="+584123334455",
        sector="retail",
        city="Valencia",
    )
    lumin = LuminAuditor(store)
    assert lumin.audit_prospect(sin_web) is None


def test_audit_all_sin_web_no_falla(memory) -> None:
    store, _ = memory
    lumin = LuminAuditor(store)
    # El prospecto 'Test Dental' tiene web pero el GET fallará (dominio
    # .example.com no resuelve) — el auditor debe manejar el error.
    resumen = lumin.audit_all(limit=5)
    assert resumen["audited"] <= 5
