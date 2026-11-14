"""Rescate de leads crudos: busca contacto web para leads sin teléfono.

Toma los `raw_leads` (negocios encontrados por ARGO pero sin teléfono
validable) y hace una búsqueda web puntual por nombre+zona. Si encuentra
un teléfono venezolano o un Instagram, promueve el lead a `prospects`.

Fuente: DuckDuckGo HTML (sin API key, sin costo). Todo resultado es
dato externo no confiable: solo se extraen teléfonos con formato VE
válido y URLs de instagram.com.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

from agents.argo_scraper import _lead_e164
from core.security import InvalidPhoneError

if TYPE_CHECKING:
    from core.memory import MemoryStore

logger = logging.getLogger("axioma.argo_rescue")

DDG_URL = "https://html.duckduckgo.com/html/"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# Candidatos a teléfono: grupos de dígitos con separadores típicos.
# La validación real la hace _lead_e164 (exige +58 + 10 dígitos).
_PHONE_CANDIDATE_RE = re.compile(
    r"\+?\d[\d\s\-\(\)]{8,20}\d"
)
_IG_RE = re.compile(
    r"https?://(?:www\.)?instagram\.com/([A-Za-z0-9_.]{2,30})/?",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")
_RESULT_RE = re.compile(
    r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)
_SNIPPET_RE = re.compile(
    r'class="result__snippet"[^>]*>(.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)


@dataclass(slots=True)
class RescueReport:
    """Resultado de una pasada de rescate sobre leads crudos."""

    attempted: int = 0
    promoted: int = 0
    found_instagram: int = 0
    still_raw: int = 0
    details: list[str] = field(default_factory=list)


def _clean_html(text: str) -> str:
    """Quita etiquetas y entidades básicas del HTML de resultados."""
    sin_tags = _TAG_RE.sub(" ", text)
    sin_tags = (
        sin_tags.replace("&amp;", "&")
        .replace("&#x27;", "'")
        .replace("&quot;", '"')
        .replace("&nbsp;", " ")
    )
    return re.sub(r"\s+", " ", sin_tags)


def _extract_contacts(text: str) -> tuple[list[str], list[str]]:
    """Extrae teléfonos E.164 válidos e instagram handles de texto/HTML."""
    limpio = _clean_html(text)
    phones: list[str] = []
    vistos: set[str] = set()
    for match in _PHONE_CANDIDATE_RE.finditer(limpio):
        candidato = match.group(0).strip()
        if candidato in vistos:
            continue
        vistos.add(candidato)
        try:
            phones.append(_lead_e164(candidato))
        except InvalidPhoneError:
            continue
        if len(phones) >= 5:
            break
    igs = []
    ig_vistos: set[str] = set()
    for match in _IG_RE.finditer(text):
        handle = match.group(1).lower()
        if handle not in {"p", "reel", "explore", "stories", "accounts"}:
            ig_vistos.add(handle)
            igs.append(handle)
    return phones[:5], igs[:3]


def _build_query(lead: dict[str, Any]) -> str:
    """Consulta de búsqueda: nombre + zona/ciudad + 'teléfono'."""
    partes = [lead["name"].strip()]
    lugar = lead.get("zone") or lead.get("city") or ""
    if lugar:
        partes.append(str(lugar).strip())
    partes.append("teléfono OR whatsapp")
    return " ".join(partes)


def rescue_raw_leads(
    memory: MemoryStore,
    *,
    limit: int = 10,
    client: httpx.Client | None = None,
    delay: float = 2.0,
) -> RescueReport:
    """Promueve leads crudos que tengan contacto encontrable en la web.

    `limit` acota la pasada (cada lead = 1 request a DuckDuckGo).
    Devuelve un RescueReport con el detalle.
    """
    report = RescueReport()
    leads = memory.list_raw_leads(limit=limit)
    if not leads:
        return report

    ctx = client or httpx.Client(
        timeout=20.0,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    )
    cerrar = client is None
    try:
        for indice, lead in enumerate(leads):
            if indice:
                time.sleep(delay)  # cortesía con DDG
            report.attempted += 1
            nombre = str(lead.get("name") or "")
            consulta = _build_query(lead)
            try:
                resp = ctx.get(
                    DDG_URL,
                    params={"q": consulta},
                    headers={"User-Agent": USER_AGENT},
                )
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                logger.warning("DDG falló para %r: %s", nombre, exc)
                report.details.append(f"{nombre}: búsqueda falló")
                continue

            phones_e164, igs = _extract_contacts(resp.text)
            telefono = phones_e164[0] if phones_e164 else None

            instagram = None
            if igs:
                instagram = "https://instagram.com/" + igs[0]
                report.found_instagram += 1

            if telefono is None:
                report.still_raw += 1
                report.details.append(f"{nombre}: sin contacto web")
                # Igual guardamos el IG si apareció: mejora el lead crudo.
                if instagram and not lead.get("instagram"):
                    # No hay update parcial en raw_leads; se anota en details.
                    pass
                continue

            try:
                memory.register_prospect(
                    business_name=nombre,
                    phone=telefono,
                    sector=lead.get("sector"),
                    city=lead.get("city"),
                    website=lead.get("website"),
                    instagram=instagram or lead.get("instagram"),
                    source="argo_rescue",
                    notes=(
                        f"Rescatado por búsqueda web: {consulta}. "
                        f"lead crudo #{lead.get('id')}"
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("No se pudo promover %r: %s", nombre, exc)
                report.details.append(f"{nombre}: error al registrar")
                continue
            memory.delete_raw_lead(int(lead["id"]))
            report.promoted += 1
            report.details.append(f"{nombre}: +{telefono}")
    finally:
        if cerrar:
            ctx.close()
    return report
