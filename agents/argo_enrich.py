"""Enriquecimiento de prospectos de ARGO.

Dos capas, ambas defensivas:

1. ``probe_website``: GET real a la web del negocio y extracción
   determinista de título, compatibilidad móvil, emails e Instagram.
2. ``enrich_with_llm``: clasificación comercial con el LLM local
   (Ollama) — tamaño, encaje con los servicios del propietario,
   ángulo de venta y una ficha legible en 2 líneas.

Si el LLM local no responde, el prospecto queda con los datos
deterministas; el enriquecimiento nunca rompe la búsqueda.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
from bs4 import BeautifulSoup

if TYPE_CHECKING:
    from core.llm import LLMClient
    from core.models import Prospect

logger = logging.getLogger(__name__)

PROBE_TIMEOUT = 8.0
MAX_PROSPECTS_ENRICH = 5
MAX_NOTES = 600
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

SYSTEM_PROMPT = (
    "Eres un analista comercial B2B. Recibes datos de un negocio "
    "venezolano y devuelves SOLO un objeto JSON válido con estas "
    "claves: \"tamano\" (micro|pequena|mediana), \"encaje\" "
    "(alto|medio|bajo según si necesita desarrollo web, IA o "
    "ciberseguridad), \"angulo\" (frase corta de venta en español), "
    "\"ficha\" (2 líneas: qué vende y su estado digital). "
    "No inventes datos que no estén en la entrada."
)


@dataclass(slots=True)
class WebsiteProbe:
    ok: bool = False
    title: str = ""
    mobile_friendly: bool = False
    emails: list[str] = field(default_factory=list)
    instagram: str | None = None
    phones: list[str] = field(default_factory=list)


def probe_website(url: str) -> WebsiteProbe:
    """Descarga la home del negocio y extrae señales comerciales."""
    sonda = WebsiteProbe()
    try:
        with httpx.Client(
            timeout=PROBE_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "es,en;q=0.8"},
        ) as client:
            respuesta = client.get(url)
        if respuesta.status_code >= 400:
            return sonda
        sonda.ok = True
        soup = BeautifulSoup(respuesta.text, "html.parser")
        if soup.title and soup.title.string:
            sonda.title = soup.title.string.strip()[:120]
        viewport = soup.find("meta", attrs={"name": "viewport"})
        sonda.mobile_friendly = bool(viewport)

        emails: list[str] = []
        instagram = None
        phones: list[str] = []
        for enlace in soup.find_all("a", href=True):
            href = str(enlace["href"])
            if href.lower().startswith("mailto:"):
                correo = href[7:].split("?")[0].strip()
                if EMAIL_RE.fullmatch(correo) and correo not in emails:
                    emails.append(correo)
            if href.lower().startswith("tel:"):
                numero = href[4:].split("?")[0].strip()
                if numero and numero not in phones:
                    phones.append(numero)
            low = href.lower()
            if "instagram.com" in low and instagram is None:
                instagram = href.strip()[:120]
        # Teléfonos en texto visible: móviles 04XX-XXXXXXX y fijos
        # 02X-XXXXXXX venezolanos, con o sin prefijo internacional.
        texto_plano = soup.get_text(" ", strip=True)
        for candidato in re.findall(
            r"(?:\+?58[\s\-]?)?(?:0?4\d{2}|0?2\d{2})[\s\-]?\d{3}[\s\-]?\d{4}",
            texto_plano,
        ):
            limpio = re.sub(r"[\s\-()]", "", candidato)
            if limpio not in phones and len(limpio) >= 10:
                phones.append(limpio)
            if len(phones) >= 3:
                break
        sonda.phones = phones[:3]
        for correo in EMAIL_RE.findall(respuesta.text[:200_000]):
            if correo not in emails and not correo.lower().endswith((
                ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"
            )):
                emails.append(correo)
            if len(emails) >= 3:
                break
        sonda.emails = emails[:3]
        sonda.instagram = instagram
    except (httpx.HTTPError, ValueError):
        pass
    return sonda


def _prospect_payload(prospect: Prospect, sonda: WebsiteProbe) -> dict[str, Any]:
    return {
        "negocio": prospect.business_name,
        "sector": prospect.sector,
        "ciudad": prospect.city,
        "telefono": prospect.phone_e164,
        "web": prospect.website,
        "web_responde": sonda.ok,
        "web_titulo": sonda.title,
        "web_mobile": sonda.mobile_friendly,
        "emails": sonda.emails,
        "instagram": prospect.instagram or sonda.instagram,
        "brecha_digital_actual": prospect.digital_gap,
        "notas": prospect.notes,
    }


def _extract_json(raw: str) -> dict[str, Any] | None:
    texto = raw.strip()
    if texto.startswith("```"):
        lineas = texto.splitlines()[1:]
        if lineas and lineas[-1].strip().startswith("```"):
            lineas = lineas[:-1]
        texto = "\n".join(lineas).strip()
    decoder = json.JSONDecoder()
    for i, char in enumerate(texto):
        if char != "{":
            continue
        try:
            valor, _ = decoder.raw_decode(texto[i:])
        except json.JSONDecodeError:
            continue
        return valor if isinstance(valor, dict) else None
    return None


async def _clasificar_una(
    llm: LLMClient, prospect: Prospect, sonda: WebsiteProbe
) -> dict[str, Any] | None:
    payload = _prospect_payload(prospect, sonda)
    try:
        raw = await llm.complete(
            system=SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": "Analiza este prospecto y devuelve el JSON.\n"
                    + json.dumps(payload, ensure_ascii=False),
                }
            ],
            temperature=0.2,
        )
    except Exception as exc:  # noqa: BLE001 - el LLM local puede estar caído
        logger.warning("LLM local falló para %r: %s", prospect.business_name, exc)
        return None
    datos = _extract_json(raw)
    if not datos:
        logger.warning("LLM local devolvió no-JSON para %r", prospect.business_name)
        return None
    return datos


def _merge_notes(prospect: Prospect, sonda: WebsiteProbe, ia: dict[str, Any] | None) -> str:
    partes: list[str] = []
    if prospect.notes:
        partes.append(prospect.notes.strip())
    if sonda.ok:
        detalle = []
        if sonda.title:
            detalle.append(f"título '{sonda.title[:60]}'")
        detalle.append("móvil" if sonda.mobile_friendly else "no móvil")
        if sonda.emails:
            detalle.append(f"email {sonda.emails[0]}")
        if sonda.instagram or prospect.instagram:
            detalle.append("instagram")
        partes.append("web: " + ", ".join(detalle))
    elif prospect.website and "web no responde" not in (prospect.notes or ""):
        partes.append("web no responde")
    if ia:
        ficha = str(ia.get("ficha") or "").strip()
        if ficha:
            partes.append("IA: " + ficha[:200])
        angulo = str(ia.get("angulo") or "").strip()
        if angulo:
            partes.append(f"ángulo: {angulo[:120]}")
        extras = []
        if ia.get("tamano"):
            extras.append(f"tamaño={ia['tamano']}")
        if ia.get("encaje"):
            extras.append(f"encaje={ia['encaje']}")
        if extras:
            partes.append("IA-meta: " + ", ".join(extras))
    notas = " | ".join(partes)
    return notas[:MAX_NOTES]


def refine_gap(sonda: WebsiteProbe, instagram: str | None) -> str | None:
    """Brecha refinada con la sonda real; None = conservar la actual."""
    if not sonda.ok:
        return None
    if sonda.mobile_friendly:
        return "bajo"
    return "medio"


async def enrich_many(
    prospects: list[Prospect],
    *,
    llm: LLMClient | None,
    max_items: int = MAX_PROSPECTS_ENRICH,
) -> list[dict[str, Any]]:
    """Sonda + clasificación IA para los prospectos indicados.

    Devuelve datos listos para actualizar la memoria; nunca lanza:
    cada prospecto se procesa de forma independiente y defensiva.
    """
    salida: list[dict[str, Any]] = []
    objetivos = prospects[:max_items]

    # 1) Sondas web en paralelo (I/O).
    sondas: list[WebsiteProbe] = []
    urls = [p.website for p in objetivos]

    async def _sonda(url: str | None) -> WebsiteProbe:
        if not url:
            return WebsiteProbe()
        return await asyncio.to_thread(probe_website, url)

    sondas = list(await asyncio.gather(*(_sonda(u) for u in urls)))

    # 2) Clasificación LLM en paralelo; si no hay LLM, se omite.
    clasificaciones: list[dict[str, Any] | None] = [None] * len(objetivos)
    if llm is not None and llm.enabled:
        resultados = await asyncio.gather(
            *(
                _clasificar_una(llm, p, s)
                for p, s in zip(objetivos, sondas, strict=True)
            ),
            return_exceptions=True,
        )
        for i, resultado in enumerate(resultados):
            if isinstance(resultado, dict):
                clasificaciones[i] = resultado
            elif resultado is not None:
                logger.warning("Enriquecimiento LLM falló: %r", resultado)

    # 3) Consolidar.
    for prospect, sonda, ia in zip(objetivos, sondas, clasificaciones, strict=True):
        notas = _merge_notes(prospect, sonda, ia)
        gap = refine_gap(sonda, prospect.instagram or sonda.instagram)
        salida.append(
            {
                "phone": prospect.phone_e164,
                "business_name": prospect.business_name,
                "email": sonda.emails[0] if sonda.emails else None,
                "instagram": prospect.instagram or sonda.instagram,
                "notes": notas,
                "digital_gap": gap,
                "encaje": (ia or {}).get("encaje"),
                "tamano": (ia or {}).get("tamano"),
            }
        )
    return salida
