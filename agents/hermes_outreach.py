"""HERMES — outreach compliant: redacta, jamás envía (Fase 6).

HERMES prepara mensajes de contacto comercial (WhatsApp, Instagram,
email) para prospectos — pero SOLO para números que pasan
`WhatsAppGuard.authorize()` (opt-in explícito, status='prospect',
sin do_not_contact, no es el número del dueño).

Reglas de oro:
    1. HERMES NUNCA envía mensajes. Solo redacta borradores.
    2. Todo borrador queda en 'pending_approval' — el humano aprueba
       y envía manualmente.
    3. Si el guardián niega la autorización, el borrador se marca
       'rejected' con la razón — queda evidencia en auditoría.
    4. El gateway de WhatsApp sigue deshabilitado: no hay envío real.

Uso típico:
    /tarea hermes mensaje de seguimiento para <prospecto>
    /tarea hermes borrador de propuesta para <prospecto>
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

from core.security import WhatsAppGuard

if TYPE_CHECKING:
    from core.llm import LLMClient
    from core.memory import MemoryStore
    from core.models import Prospect

logger = logging.getLogger("axioma.hermes")

SYSTEM_PROMPT = (
    "Eres HERMES, redactora de mensajes comerciales para un estudio "
    "web independiente en LatAm. Escribes mensajes de WhatsApp "
    "cortos, humanos y directos — máximo 4-5 líneas, sin saludos "
    "corporativos ni emojis excesivos. Español neutro con calidez "
    "local. Una sola pregunta o CTA al final. Nunca presiones ni "
    "mientas; el objetivo es abrir conversación, no cerrar."
)


class HermesOutreach:
    """Redacta borradores de outreach solo para prospectos autorizados."""

    def __init__(
        self,
        memory: MemoryStore,
        llm: LLMClient | None = None,
        guard: WhatsAppGuard | None = None,
    ) -> None:
        self.memory = memory
        self.llm = llm
        self.guard = guard or WhatsAppGuard(memory)

    # ------------------------------------------------------------------
    # Redacción
    # ------------------------------------------------------------------
    def draft_message(
        self,
        *,
        prospect: Prospect,
        instructions: str,
        channel: str = "whatsapp",
    ) -> dict[str, Any]:
        """Redacta un borrador si el guardián autoriza; si no, lo rechaza."""
        channel = (channel or "whatsapp").lower()
        if channel not in {"whatsapp", "instagram", "email"}:
            channel = "whatsapp"

        decision = self.guard.authorize(
            prospect.phone_e164, actor="hermes", purpose="outreach_draft"
        )
        guard_tag = "allowed" if decision.allowed else f"denied:{decision.reason}"

        if not decision.allowed:
            draft_id = self.memory.save_outreach_draft(
                prospect_id=prospect.id,
                channel=channel,
                body="",
                guard_decision=guard_tag,
                status="rejected",
            )
            return {
                "draft_id": draft_id,
                "status": "rejected",
                "reason": decision.reason,
            }

        body = self._draft(prospect=prospect, instructions=instructions)
        draft_id = self.memory.save_outreach_draft(
            prospect_id=prospect.id,
            channel=channel,
            body=body,
            guard_decision=guard_tag,
            status="pending_approval",
        )
        return {
            "draft_id": draft_id,
            "status": "pending_approval",
            "body": body,
        }

    def _draft(self, *, prospect: Prospect, instructions: str) -> str:
        contexto = (
            f"Negocio: {prospect.business_name}\n"
            f"Sector: {prospect.sector or 'no especificado'}\n"
            f"Ciudad: {prospect.city or 'no especificada'}\n"
            f"Brecha digital: {prospect.digital_gap or 'no evaluada'}\n"
            f"Web: {prospect.website or 'sin web'}\n"
            f"Instagram: {prospect.instagram or 'sin IG'}"
        )
        prompt = (
            f"Redacta un mensaje de contacto comercial con esta "
            f"instrucción:\n{instructions}\n\n"
            f"Datos del prospecto:\n{contexto}\n\n"
            "Devuelve SOLO el texto del mensaje, sin comillas ni "
            "explicaciones. Si el gancho natural es un dato verificado "
            "(sin web, IG inactivo), úsalo; si no, enfoque genérico "
            "de valor."
        )
        if self.llm is not None and self.llm.enabled:
            try:
                raw = asyncio.run(
                    self.llm.complete(
                        system=SYSTEM_PROMPT,
                        messages=[{"role": "user", "content": prompt}],
                        temperature=0.6,
                    )
                )
                body = raw.strip().strip('"').strip()
                if body:
                    return body[:2000]
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM de HERMES falló, uso plantilla: %s", exc)
        return self._fallback(prospect, instructions)

    @staticmethod
    def _fallback(prospect: Prospect, instructions: str) -> str:
        gap = prospect.digital_gap or "no evaluada"
        if prospect.website:
            gancho = f"vi que {prospect.business_name} ya tiene presencia digital"
        else:
            gancho = f"noté que {prospect.business_name} no tiene página web propia"
        return (
            f"Hola, buenas. Soy Alexander, desarrollo web para negocios. "
            f"{gancho} (brecha digital: {gap}). Trabajo con negocios de "
            f"{prospect.city or 'la región'} que quieren verse más "
            f"profesionales en internet.\n\n"
            f"Contexto de la tarea: {instructions[:200]}\n\n"
            "¿Les interesa que les cuente cómo funciona? Sin compromiso."
        )

    # ------------------------------------------------------------------
    # Worker
    # ------------------------------------------------------------------
    def run_task(self, task_id: int) -> str:
        task = self.memory.get_task(task_id)
        if task is None:
            return f"La tarea #{task_id} no existe."
        if task["agent"] != "hermes":
            return f"La tarea #{task_id} no es de HERMES."

        self.memory.update_task(task_id, status="running")
        try:
            payload = json.loads(task.get("payload_json") or "{}")
            instructions = str(payload.get("instructions") or "").strip()
            if not instructions:
                raise ValueError("HERMES necesita instrucciones de mensaje")

            prospect = self._find_prospect(instructions)
            if prospect is None:
                raise ValueError(
                    "No encontré el prospecto en las instrucciones — "
                    "usa el nombre exacto del negocio"
                )
            resultado = self.draft_message(
                prospect=prospect, instructions=instructions
            )
            resumen = {
                "drafted": 1,
                "draft": resultado,
                "sent": False,
                "note": "HERMES nunca envía — revisa y envía manualmente",
            }
        except Exception as exc:
            logger.exception("HERMES falló en la tarea #%s", task_id)
            self.memory.update_task(task_id, status="failed", error=str(exc)[:400])
            return f"HERMES no pudo redactar el mensaje: {exc}"

        self.memory.update_task(task_id, status="done", result=resumen)
        if resultado["status"] == "rejected":
            return (
                f"HERMES bloqueó el outreach a {prospect.business_name}: "
                f"{resultado['reason']}. Sin opt-in no hay contacto."
            )
        return (
            f"HERMES redactó un borrador para {prospect.business_name} "
            f"(draft #{resultado['draft_id']}) — pendiente de tu aprobación. "
            f"Nada se envía automáticamente."
        )

    def process_pending(self, *, limit: int = 3) -> list[str]:
        tareas = [
            t
            for t in self.memory.list_tasks(status="pending", limit=50)
            if t["agent"] == "hermes"
        ][:limit]
        return [self.run_task(int(t["id"])) for t in tareas]

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    def _find_prospect(self, instructions: str) -> Prospect | None:
        lower = instructions.lower()
        for p in self.memory.list_prospects(limit=200):
            if p.business_name.lower() in lower:
                return p
        return None
