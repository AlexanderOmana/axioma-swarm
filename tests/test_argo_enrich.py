"""Pruebas del enriquecimiento de ARGO (sonda web + LLM local)."""

from __future__ import annotations

import asyncio
import json

from agents import argo_enrich
from agents.argo_enrich import WebsiteProbe, enrich_many


class FakeLLM:
    enabled = True

    def __init__(self, respuesta: str) -> None:
        self.respuesta = respuesta
        self.llamadas = 0

    async def complete(self, *, system, messages, temperature=0.1):
        self.llamadas += 1
        return self.respuesta


def test_extract_json_robusto() -> None:
    assert argo_enrich._extract_json('{"a": 1}') == {"a": 1}
    assert argo_enrich._extract_json('```json\n{"a": 2}\n```') == {"a": 2}
    assert argo_enrich._extract_json("no json aqui") is None


def test_refine_gap() -> None:
    assert argo_enrich.refine_gap(WebsiteProbe(ok=True, mobile_friendly=True), None) == "bajo"
    assert argo_enrich.refine_gap(WebsiteProbe(ok=True, mobile_friendly=False), None) == "medio"
    assert argo_enrich.refine_gap(WebsiteProbe(ok=False), "ig") is None


def test_enrich_many_con_llm_falso(memory, monkeypatch) -> None:
    prospecto = memory.register_prospect(
        business_name="Ferreteria El Tornillo",
        phone="+584121112233",
        sector="ferreteria",
        city="Caracas",
        website="https://ferre.example.com",
        source="test",
    )
    sonda = WebsiteProbe(
        ok=True,
        title="Ferreteria El Tornillo",
        mobile_friendly=True,
        emails=["ventas@ferre.example.com"],
        instagram="https://instagram.com/eltornillo",
    )
    monkeypatch.setattr(argo_enrich, "probe_website", lambda url: sonda)
    llm = FakeLLM(
        json.dumps(
            {
                "tamano": "pequena",
                "encaje": "alto",
                "angulo": "Su web no vende online",
                "ficha": "Ferreteria de barrio sin e-commerce",
            }
        )
    )

    salida = asyncio.run(enrich_many([prospecto], llm=llm))
    assert len(salida) == 1
    item = salida[0]
    assert item["email"] == "ventas@ferre.example.com"
    assert item["digital_gap"] == "bajo"
    assert item["encaje"] == "alto"
    assert "IA: Ferreteria de barrio" in item["notes"]
    assert "web: " in item["notes"]
    assert llm.llamadas == 1


def test_enrich_many_sin_llm_no_rompe(memory, monkeypatch) -> None:
    prospecto = memory.register_prospect(
        business_name="Negocio Simple",
        phone="+584129998877",
        source="test",
    )
    monkeypatch.setattr(
        argo_enrich, "probe_website", lambda url: WebsiteProbe(ok=False)
    )
    salida = asyncio.run(enrich_many([prospecto], llm=None))
    assert len(salida) == 1
    assert salida[0]["digital_gap"] is None
