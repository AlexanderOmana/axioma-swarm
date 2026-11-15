"""LUMIERE — generación de contenido con revisión humana (Fase 5).

Crea borradores de contenido de marketing — posts de Instagram,
captions, bio, guiones y textos de pitch — usando el LLM local de
Ollama. Regla de oro:

    NADA se publica sin aprobación humana.

Todo contenido nace con status='pending_review' en `content_items`.
El humano revisa y marca 'approved' o 'rejected' antes de usarlo.
LUMIERE nunca publica ni programa posts.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.llm import LLMClient
    from core.memory import MemoryStore

from agents.lumiere_video import LumiereVideo
from config.settings import Settings

logger = logging.getLogger("axioma.lumiere")

SYSTEM_PROMPT = (
    "Eres LUMIERE, creadora de contenido para negocios locales en "
    "LatAm. Escribes posts de Instagram, captions, bios y guiones con "
    "voz humana y local — nunca corporativa ni con emojis excesivos. "
    "Reglas: español neutro con giros locales cuando aplique; máximo "
    "una llamada a la acción por pieza; nada de hashtags genéricos "
    "masivos; el contenido debe sonar como lo escribiría el dueño "
    "del negocio, no una agencia."
)

KINDS = ("post", "caption", "pitch", "bio", "guion")


class LumiereMedia:
    """Genera borradores de contenido pendientes de revisión."""

    def __init__(
        self,
        memory: MemoryStore,
        llm: LLMClient | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.memory = memory
        self.llm = llm
        self.settings = settings
        self._video: LumiereVideo | None = None

    # ------------------------------------------------------------------
    # Generación
    # ------------------------------------------------------------------
    def generate(
        self, *, kind: str, instructions: str, topic: str | None = None
    ) -> dict[str, Any]:
        kind = (kind or "post").lower()
        if kind not in KINDS:
            kind = "post"
        body = self._draft(kind=kind, instructions=instructions)
        item_id = self.memory.save_content(
            kind=kind,
            topic=topic or instructions.strip()[:80],
            body=body,
            status="pending_review",
        )
        return {"content_id": item_id, "kind": kind}

    def _draft(self, *, kind: str, instructions: str) -> str:
        prompt = (
            f"Crea un borrador de tipo '{kind}' con esta instrucción:\n"
            f"{instructions}\n\n"
            "Devuelve SOLO el contenido listo para usar, sin "
            "preámbulos ni explicaciones. Si es un post, incluye el "
            "texto del caption completo con saltos de línea. Si es "
            "un guion, formato con escenas/acciones."
        )
        if self.llm is not None and self.llm.enabled:
            try:
                raw = asyncio.run(
                    self.llm.complete(
                        system=SYSTEM_PROMPT,
                        messages=[{"role": "user", "content": prompt}],
                        temperature=0.7,
                    )
                )
                body = raw.strip()
                if body:
                    return body[:8000]
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM de LUMIERE falló, uso plantilla: %s", exc)
        return (
            f"[{kind.upper()} — BORRADOR]\n\n"
            f"Instrucción: {instructions}\n\n"
            "[Completar manualmente el contenido.]"
        )

    # ------------------------------------------------------------------
    # Worker
    # ------------------------------------------------------------------
    def run_task(self, task_id: int) -> str:
        task = self.memory.get_task(task_id)
        if task is None:
            return f"La tarea #{task_id} no existe."
        if task["agent"] != "lumiere":
            return f"La tarea #{task_id} no es de LUMIERE."

        self.memory.update_task(task_id, status="running")
        try:
            payload = json.loads(task.get("payload_json") or "{}")
            instructions = str(payload.get("instructions") or "").strip()
            if not instructions:
                raise ValueError("LUMIERE necesita instrucciones de contenido")
            if self._is_video_request(instructions):
                resultado = self._handle_video(instructions)
                resumen = {
                    "generated": 1,
                    "video": resultado,
                    "needs_review": True,
                }
            else:
                kind = self._parse_kind(instructions)
                resultado = self.generate(kind=kind, instructions=instructions)
                resumen = {"generated": 1, "content": resultado, "needs_review": True}
        except Exception as exc:
            logger.exception("LUMIERE falló en la tarea #%s", task_id)
            self.memory.update_task(task_id, status="failed", error=str(exc)[:400])
            return f"LUMIERE no pudo generar el contenido: {exc}"

        self.memory.update_task(task_id, status="done", result=resumen)
        if "video" in resumen:
            v = resumen["video"]
            return (
                f"LUMIERE-VIDEO generó '{v['title']}' "
                f"({v['duration_s']}s) → {v['html']}. "
                "Pendiente de revisión; para renderizar a .webm usa "
                "tools/video-render en el host."
            )
        return (
            f"LUMIERE generó un {resultado['kind']} (item #{resultado['content_id']}) "
            f"— pendiente de tu revisión antes de publicar."
        )

    def process_pending(self, *, limit: int = 3) -> list[str]:
        tareas = [
            t
            for t in self.memory.list_tasks(status="pending", limit=50)
            if t["agent"] == "lumiere"
        ][:limit]
        return [self.run_task(int(t["id"])) for t in tareas]

    @staticmethod
    def _is_video_request(instructions: str) -> bool:
        low = instructions.lower()
        return any(
            k in low
            for k in ("video", "reel", "short", "tiktok", "animad")
        )

    def _handle_video(self, instructions: str) -> dict[str, Any]:
        """Delega al pipeline de video (storyboard → HTML animado)."""
        if self._video is None:
            export_dir = (
                self.settings.video_export_dir
                if self.settings is not None
                else "/app/exports/videos"
            )
            self._video = LumiereVideo(
                self.memory, llm=self.llm, export_dir=export_dir
            )
        return self._video.generate_video(instructions=instructions)

    @staticmethod
    def _parse_kind(instructions: str) -> str:
        lower = instructions.lower()
        for kind in KINDS:
            if kind in lower:
                return kind
        return "post"
