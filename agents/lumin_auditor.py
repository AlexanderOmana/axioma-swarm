"""LUMIN — auditor pasivo de sitios web de prospectos (Fase 3).

Revisa la web de cada prospecto con peticiones de solo lectura y
produce un diagnóstico accionable para el pitch comercial:

- HTTP status y URL final tras redirects → detecta dominios
  secuestrados/vencidos (ej. dentalesmedellin.com → underbellyjax.com)
- SSL: HTTPS válido y días restantes del certificado
- Performance: tiempo de respuesta
- Mobile: meta viewport
- Headers de seguridad: HSTS, CSP, X-Frame-Options, etc.
- Relevancia: ¿la página menciona el negocio o su sector?
  (una web que responde 200 pero es de otro negocio = secuestrada)
- Contacto visible: tel:, mailto:, redes sociales

Nada de esto explota ni ataca: solo GET/HEAD y parseo pasivo.
El resumen con IA usa el LLM local de Ollama; si falla, la
auditoría determinista igual se guarda.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
import ssl
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup

if TYPE_CHECKING:
    from core.llm import LLMClient
    from core.memory import MemoryStore
    from core.models import Prospect

logger = logging.getLogger("axioma.lumin")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
PROBE_TIMEOUT = 12.0
MAX_AUDITS_PER_TASK = 15
MAX_LLM_SUMMARIES = 8

SECURITY_HEADERS = {
    "strict-transport-security": "HSTS",
    "content-security-policy": "CSP",
    "x-frame-options": "X-Frame-Options",
    "x-content-type-options": "X-Content-Type-Options",
    "referrer-policy": "Referrer-Policy",
    "permissions-policy": "Permissions-Policy",
}

SYSTEM_PROMPT = (
    "Eres un auditor web B2B. Recibes el resultado técnico de la "
    "auditoría de la web de un negocio y escribes un diagnóstico de "
    "máximo 3 líneas en español, tono directo y comercial: qué está "
    "mal, por qué le cuesta clientes y qué debería hacerse. "
    "No inventes datos que no estén en la entrada."
)


@dataclass(slots=True)
class SiteAuditResult:
    """Resultado determinista de la auditoría de un sitio."""

    url: str
    http_status: int | None = None
    final_url: str | None = None
    ssl_ok: bool | None = None
    ssl_days_left: int | None = None
    response_ms: int | None = None
    mobile_ok: bool = False
    security_headers: list[str] = field(default_factory=list)
    missing_headers: list[str] = field(default_factory=list)
    security_score: int = 0
    relevance_score: int = 0
    hijacked: bool = False
    title: str = ""
    phones: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def score(self) -> int:
        """Score 0-100: penaliza caída, secuestro, SSL, headers, relevancia."""
        if self.error and self.http_status is None:
            return 0
        score = 100
        if self.hijacked:
            score -= 50
        if self.http_status and self.http_status >= 400:
            score -= 40
        elif self.http_status is None:
            score -= 30
        if self.ssl_ok is False:
            score -= 15
        score -= (6 - min(len(self.security_headers), 6)) * 5
        if self.relevance_score == 0:
            score -= 25
        if not self.mobile_ok:
            score -= 10
        return max(0, min(100, score))


def _domain(url: str) -> str:
    host = urlsplit(url if "://" in url else f"https://{url}").hostname or ""
    return host.lower().removeprefix("www.")


def _ssl_days_left(host: str, timeout: float = 6.0) -> tuple[bool, int | None]:
    """Verifica el certificado TLS del host; devuelve (ok, días restantes)."""
    try:
        ctx = ssl.create_default_context()
        with (
            socket.create_connection((host, 443), timeout=timeout) as sock,
            ctx.wrap_socket(sock, server_hostname=host) as tls,
        ):
            cert = tls.getpeercert()
        expira = ssl.cert_time_to_seconds(cert["notAfter"])
        dias = int((expira - time.time()) / 86400)
        return True, dias
    except Exception:  # noqa: BLE001 - cualquier fallo = ssl no verificable
        return False, None


def _relevance(business_name: str, sector: str | None, title: str, text: str) -> int:
    """0-100: ¿la página menciona el negocio o su sector?

    Una web que responde pero no menciona ni el nombre ni el rubro
    probablemente es un dominio secuestrado o una web genérica ajena.
    """
    nombre_tokens = [
        t for t in re.findall(r"[a-záéíóúñ]{4,}", business_name.lower())
        if t not in {"centro", "clinica", "clínica", "servicio", "servicios"}
    ]
    sector_tokens = [
        t for t in re.findall(r"[a-záéíóúñ]{4,}", (sector or "").lower())
    ]
    blob = f"{title} {text[:8000]}".lower()
    hits = sum(1 for t in nombre_tokens if t in blob)
    sector_hits = sum(1 for t in sector_tokens if t in blob)
    score = min(100, hits * 40 + sector_hits * 15)
    return score


def audit_url(
    url: str,
    *,
    business_name: str = "",
    sector: str | None = None,
    client: httpx.Client | None = None,
) -> SiteAuditResult:
    """Audita una URL de forma pasiva y devuelve el resultado."""
    resultado = SiteAuditResult(url=url)
    destino = url if "://" in url else f"https://{url}"
    host = _domain(destino)

    try:
        inicio = time.monotonic()
        with httpx.Client(
            timeout=PROBE_TIMEOUT,
            follow_redirects=True,
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "es,en;q=0.8",
            },
        ) as ctx:
            resp = ctx.get(destino)
        resultado.response_ms = int((time.monotonic() - inicio) * 1000)
        resultado.http_status = resp.status_code
        resultado.final_url = str(resp.url)
    except httpx.HTTPError as exc:
        resultado.error = str(exc)[:200]
        resultado.findings.append(f"No se pudo conectar: {exc.__class__.__name__}")
        return resultado

    # Detección de dominio secuestrado: el host final difiere del pedido.
    host_final = _domain(resultado.final_url or "")
    if host_final and host and host_final != host:
        resultado.hijacked = True
        resultado.findings.append(
            f"El dominio redirige a otro sitio ({host_final}) — "
            "posible expiración o venta del dominio"
        )

    # SSL solo si el esquema es https.
    if urlsplit(resultado.final_url or destino).scheme == "https":
        host_ssl = urlsplit(resultado.final_url or destino).hostname or host
        ok, dias = _ssl_days_left(host_ssl)
        resultado.ssl_ok = ok
        resultado.ssl_days_left = dias
        if ok and dias is not None and dias < 30:
            resultado.findings.append(
                f"Certificado SSL expira en {dias} días"
            )
    else:
        resultado.ssl_ok = False
        resultado.findings.append("El sitio no usa HTTPS")

    # Headers de seguridad.
    headers = {k.lower(): v for k, v in resp.headers.items()}
    presentes = [name for h, name in SECURITY_HEADERS.items() if h in headers]
    faltantes = [name for h, name in SECURITY_HEADERS.items() if h not in headers]
    resultado.security_headers = presentes
    resultado.missing_headers = faltantes
    resultado.security_score = round(len(presentes) / len(SECURITY_HEADERS) * 100)
    if faltantes:
        resultado.findings.append(
            f"Faltan headers de seguridad: {', '.join(faltantes[:3])}"
        )

    # Parseo del HTML (solo si la respuesta es HTML).
    content_type = headers.get("content-type", "")
    if "html" in content_type or resp.text[:200].lstrip().startswith("<"):
        soup = BeautifulSoup(resp.text[:300_000], "html.parser")
        resultado.title = (soup.title.string or "").strip()[:120] if soup.title else ""
        viewport = soup.find("meta", attrs={"name": "viewport"})
        resultado.mobile_ok = bool(viewport)
        if not resultado.mobile_ok:
            resultado.findings.append("Sin meta viewport — no es mobile-friendly")

        phones: list[str] = []
        emails: list[str] = []
        for a in soup.find_all("a", href=True):
            href = str(a["href"])
            low = href.lower()
            if low.startswith("tel:") and len(phones) < 3:
                phones.append(href[4:].split("?")[0].strip())
            if low.startswith("mailto:") and len(emails) < 3:
                emails.append(href[7:].split("?")[0].strip())
        resultado.phones = phones
        resultado.emails = emails

        texto = soup.get_text(" ", strip=True)
        resultado.relevance_score = _relevance(
            business_name, sector, resultado.title, texto
        )
        if resultado.relevance_score == 0 and business_name:
            resultado.findings.append(
                "La página no menciona el negocio ni su sector — "
                "posible web ajena o dominio reutilizado"
            )
    else:
        resultado.findings.append(
            f"Respuesta no-HTML ({content_type or 'desconocido'})"
        )

    return resultado


class LuminAuditor:
    """Auditor LUMIN: revisa webs de prospectos y guarda diagnósticos."""

    def __init__(
        self,
        memory: MemoryStore,
        *,
        llm: LLMClient | None = None,
    ) -> None:
        self.memory = memory
        self.llm = llm

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def audit_prospect(self, prospect: Prospect) -> SiteAuditResult | None:
        """Audita la web de un prospecto y guarda el resultado."""
        if not prospect.website:
            return None
        resultado = audit_url(
            prospect.website,
            business_name=prospect.business_name,
            sector=prospect.sector,
        )
        ai_summary = self._ai_summary(prospect, resultado)
        self.memory.save_site_audit(
            prospect_id=prospect.id,
            url=resultado.url,
            http_status=resultado.http_status,
            final_url=resultado.final_url,
            ssl_ok=resultado.ssl_ok,
            ssl_days_left=resultado.ssl_days_left,
            response_ms=resultado.response_ms,
            mobile_ok=resultado.mobile_ok,
            security_score=resultado.security_score,
            relevance_score=resultado.relevance_score,
            hijacked=resultado.hijacked,
            findings={"items": resultado.findings, "title": resultado.title},
            ai_summary=ai_summary,
            score=resultado.score,
        )
        return resultado

    def audit_all(self, *, limit: int = 15) -> dict[str, Any]:
        """Audita todos los prospectos con web, hasta `limit`."""
        prospectos = [
            p for p in self.memory.list_prospects(limit=100) if p.website
        ][:limit]
        resultados: list[dict[str, Any]] = []
        for p in prospectos:
            res = self.audit_prospect(p)
            if res is not None:
                resultados.append(
                    {
                        "prospect_id": p.id,
                        "business": p.business_name,
                        "url": p.website,
                        "score": res.score,
                        "hijacked": res.hijacked,
                        "status": res.http_status,
                    }
                )
        return {
            "audited": len(resultados),
            "results": resultados,
        }

    def run_task(self, task_id: int) -> str:
        """Ejecuta una tarea 'lumin' pendiente y devuelve el resumen."""
        task = self.memory.get_task(task_id)
        if task is None:
            return f"La tarea #{task_id} no existe."
        if task["agent"] != "lumin":
            return f"La tarea #{task_id} no es de LUMIN."

        self.memory.update_task(task_id, status="running")
        try:
            payload = json.loads(task.get("payload_json") or "{}")
            instructions = str(payload.get("instructions") or "").strip()
            limit = int(payload.get("limit") or 10)
            if "todos" in instructions.lower() or not instructions:
                resumen = self.audit_all(limit=limit)
            else:
                # Buscar prospecto por nombre en las instrucciones.
                objetivo = None
                for p in self.memory.list_prospects(limit=100):
                    if p.business_name.lower() in instructions.lower():
                        objetivo = p
                        break
                if objetivo is None or not objetivo.website:
                    raise ValueError(
                        "No encontré un prospecto con web que coincida "
                        f"con '{instructions[:60]}'"
                    )
                res = self.audit_prospect(objetivo)
                resumen = {
                    "audited": 1,
                    "results": [
                        {
                            "prospect_id": objetivo.id,
                            "business": objetivo.business_name,
                            "score": res.score if res else None,
                            "hijacked": res.hijacked if res else False,
                        }
                    ],
                }
        except Exception as exc:
            logger.exception("LUMIN falló en la tarea #%s", task_id)
            self.memory.update_task(
                task_id, status="failed", error=str(exc)[:400]
            )
            return f"LUMIN no pudo completar la auditoría: {exc}"

        self.memory.update_task(
            task_id, status="done", result=resumen
        )
        return self._summary_text(resumen)

    def process_pending(self, *, limit: int = 3) -> list[str]:
        """Drena hasta `limit` tareas lumin pendientes."""
        tareas = [
            t
            for t in self.memory.list_tasks(status="pending", limit=50)
            if t["agent"] == "lumin"
        ][:limit]
        return [self.run_task(int(t["id"])) for t in tareas]

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    def _ai_summary(
        self, prospect: Prospect, resultado: SiteAuditResult
    ) -> str | None:
        """Diagnóstico IA local; None si no hay LLM o falla."""
        if self.llm is None or not resultado.findings and resultado.score >= 80:
            return None
        try:
            datos = {
                "negocio": prospect.business_name,
                "sector": prospect.sector,
                "ciudad": prospect.city,
                "url": resultado.url,
                "url_final": resultado.final_url,
                "http_status": resultado.http_status,
                "score": resultado.score,
                "ssl_ok": resultado.ssl_ok,
                "ssl_dias": resultado.ssl_days_left,
                "mobile": resultado.mobile_ok,
                "headers_faltantes": resultado.missing_headers,
                "relevancia": resultado.relevance_score,
                "secuestrada": resultado.hijacked,
                "hallazgos": resultado.findings[:8],
            }
            return asyncio.run(self._resumir(datos))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Resumen IA de LUMIN falló: %s", exc)
            return None

    async def _resumir(self, datos: dict[str, Any]) -> str:
        raw = await self.llm.complete(
            system=SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": json.dumps(datos, ensure_ascii=False),
                }
            ],
            temperature=0.2,
        )
        return raw.strip()[:500]

    @staticmethod
    def _summary_text(resumen: dict[str, Any]) -> str:
        items = resumen.get("results") or []
        lineas = [
            f"LUMIN auditó {resumen.get('audited', 0)} sitios:",
        ]
        for r in items[:12]:
            flag = " 🚨" if r.get("hijacked") else ""
            lineas.append(
                f"- {r['business']}: score {r.get('score')}{flag}"
            )
        if len(items) > 12:
            lineas.append(f"- …y {len(items) - 12} más")
        lineas.append("Detalle con /auditorias o listar_tareas.")
        return "\n".join(lineas)
