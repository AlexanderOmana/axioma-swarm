"""THEMIS — documentos legales y comerciales con revisión humana (Fase 4).

Genera borradores de documentos de negocio — propuestas de servicios,
contratos de desarrollo web, NDAs y cotizaciones formales — usando el
LLM local de Ollama. Regla de oro:

    NADA sale de THEMIS sin aprobación humana.

Todo documento nace con status='pending_review' en la tabla
`documents`. El humano revisa (list_documents / Telegram) y cambia el
estado a 'approved' antes de usarlo. THEMIS nunca envía ni publica.

Uso típico:
    /tarea themis propuesta para Panadería La Crocantina
    /tarea themis contrato para dentales Medellín
    /tarea themis nda genérico para nuevo cliente
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.llm import LLMClient
    from core.memory import MemoryStore
    from core.models import Prospect

logger = logging.getLogger("axioma.themis")

SYSTEM_PROMPT = (
    "Eres THEMIS, asesora legal y documental de un estudio independiente "
    "de desarrollo web en Venezuela/LatAm. Redactas documentos de negocio "
    "claros, profesionales y honestos en español. Reglas: precios solo "
    "si se te dan explícitamente; nunca inventes datos del cliente; "
    "incluye siempre cláusula de que el documento es borrador y requiere "
    "revisión. Tono formal pero cercano, sin jerga innecesaria."
)

DOC_TYPES = {
    "propuesta": "Propuesta de servicios web",
    "contrato": "Contrato de servicios de desarrollo",
    "nda": "Acuerdo de confidencialidad (NDA)",
    "cotizacion": "Cotización formal",
    "otro": "Documento de negocio",
}


class ThemisLegal:
    """Genera documentos de negocio pendientes de revisión humana."""

    def __init__(self, memory: MemoryStore, llm: LLMClient | None = None) -> None:
        self.memory = memory
        self.llm = llm

    # ------------------------------------------------------------------
    # Generación
    # ------------------------------------------------------------------
    def generate_document(
        self,
        *,
        doc_type: str,
        instructions: str,
        prospect: Prospect | None = None,
    ) -> dict[str, Any]:
        """Genera un borrador y lo guarda como pending_review."""
        doc_type = (doc_type or "otro").lower()
        if doc_type not in DOC_TYPES:
            doc_type = "otro"
        body = self._draft(doc_type=doc_type, instructions=instructions, prospect=prospect)
        title = self._title(doc_type, instructions, prospect)
        doc_id = self.memory.save_document(
            doc_type=doc_type,
            title=title,
            body_md=body,
            prospect_id=prospect.id if prospect else None,
            status="pending_review",
        )
        return {"document_id": doc_id, "doc_type": doc_type, "title": title}

    def _title(self, doc_type: str, instructions: str, prospect: Prospect | None) -> str:
        if prospect is not None:
            return f"{DOC_TYPES[doc_type]} — {prospect.business_name}"
        snippet = instructions.strip()[:60]
        return f"{DOC_TYPES[doc_type]} — {snippet or 'general'}"

    def _draft(
        self,
        *,
        doc_type: str,
        instructions: str,
        prospect: Prospect | None,
    ) -> str:
        contexto = self._contexto(prospect, instructions)
        prompt = (
            f"Redacta un documento tipo '{doc_type}' con esta instrucción:\n"
            f"{instructions}\n\n"
            f"Contexto del cliente/prospecto:\n{contexto}\n\n"
            "Devuelve SOLO el documento en Markdown, sin preámbulos ni "
            "explicaciones. Estructura clara con encabezados. Si faltan "
            "datos (precios, alcance), usa placeholders entre corchetes "
            "como [PRECIO] o [ALCANCE] para que el humano los complete."
        )
        if self.llm is not None and self.llm.enabled:
            try:
                raw = asyncio.run(
                    self.llm.complete(
                        system=SYSTEM_PROMPT,
                        messages=[{"role": "user", "content": prompt}],
                        temperature=0.3,
                    )
                )
                body = raw.strip()
                if body:
                    return body[:12000]
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM de THEMIS falló, uso plantilla: %s", exc)
        return self._fallback(doc_type, contexto, instructions)

    def _contexto(self, prospect: Prospect | None, instructions: str) -> str:
        if prospect is None:
            return f"(sin prospecto específico) Instrucciones: {instructions}"
        lineas = [
            f"Negocio: {prospect.business_name}",
            f"Sector: {prospect.sector or 'no especificado'}",
            f"Ciudad: {prospect.city or 'no especificada'}",
            f"Teléfono: {prospect.phone_e164}",
            f"Email: {prospect.email or 'no registrado'}",
            f"Web: {prospect.website or 'sin web'}",
            f"Instagram: {prospect.instagram or 'sin IG'}",
            f"Brecha digital: {prospect.digital_gap or 'no evaluada'}",
        ]
        if prospect.notes:
            lineas.append(f"Notas: {prospect.notes[:300]}")
        return "\n".join(lineas)

    @staticmethod
    def _fallback(doc_type: str, contexto: str, instructions: str) -> str:
        return (
            f"# {DOC_TYPES[doc_type]}\n\n"
            f"> **BORRADOR GENERADO POR THEMIS — REQUIERE REVISIÓN HUMANA**\n\n"
            f"## Contexto\n\n{contexto}\n\n"
            f"## Instrucción recibida\n\n{instructions}\n\n"
            "## Contenido\n\n"
            "[Completar manualmente: alcance, entregables, plazos, "
            "condiciones de pago y firmas.]\n\n"
            "---\n"
            "_Documento interno generado automáticamente. Revisar antes "
            "de enviar al cliente._"
        )

    # ------------------------------------------------------------------
    # Worker
    # ------------------------------------------------------------------
    def run_task(self, task_id: int) -> str:
        task = self.memory.get_task(task_id)
        if task is None:
            return f"La tarea #{task_id} no existe."
        if task["agent"] != "themis":
            return f"La tarea #{task_id} no es de THEMIS."

        self.memory.update_task(task_id, status="running")
        try:
            payload = json.loads(task.get("payload_json") or "{}")
            instructions = str(payload.get("instructions") or "").strip()
            if not instructions:
                raise ValueError("THEMIS necesita instrucciones (tipo de documento y cliente)")

            doc_type = self._parse_doc_type(instructions)
            prospect = self._find_prospect(instructions)
            resultado = self.generate_document(
                doc_type=doc_type, instructions=instructions, prospect=prospect
            )
            resumen = {
                "generated": 1,
                "document": resultado,
                "needs_review": True,
            }
        except Exception as exc:
            logger.exception("THEMIS falló en la tarea #%s", task_id)
            self.memory.update_task(task_id, status="failed", error=str(exc)[:400])
            return f"THEMIS no pudo generar el documento: {exc}"

        self.memory.update_task(task_id, status="done", result=resumen)
        return (
            f"THEMIS generó '{resultado['title']}' (doc #{resultado['document_id']}) "
            f"— pendiente de tu revisión. Nada se envía sin aprobación."
        )

    def process_pending(self, *, limit: int = 3) -> list[str]:
        tareas = [
            t
            for t in self.memory.list_tasks(status="pending", limit=50)
            if t["agent"] == "themis"
        ][:limit]
        return [self.run_task(int(t["id"])) for t in tareas]

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_doc_type(instructions: str) -> str:
        lower = instructions.lower()
        for key in DOC_TYPES:
            if key in lower:
                return key
        return "otro"

    def _find_prospect(self, instructions: str) -> Prospect | None:
        lower = instructions.lower()
        for p in self.memory.list_prospects(limit=200):
            if p.business_name.lower() in lower:
                return p
        return None
