"""LUMIERE Video — reels y shorts animados para negocios (Fase 5+).

Pipeline local y liviano (no requiere GPU ni ffmpeg):

    instrucciones → LLM genera storyboard JSON → HTML animado
    autocontenido (1080×1920) → se guarda en exports/videos/

El render a video real (.webm) se hace en el host con Playwright
grabando la página — ver skill `lumiere-video` y
`tools/video-render/render.mjs`. Este agente produce la fuente
animada + el storyboard; el video se renderiza después.

Nunca publica nada: el resultado queda como archivo + registro en
`content_items` (kind='video_guion') pendiente de revisión.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.llm import LLMClient
    from core.memory import MemoryStore

logger = logging.getLogger("axioma.lumiere_video")

SYSTEM_PROMPT = (
    "Eres director de contenido corto para negocios locales en LatAm. "
    "Diseñas storyboards de video vertical (Reels/Shorts) de 15-30 "
    "segundos: 4 a 6 escenas. Devuelves SOLO JSON válido con esta "
    "forma exacta:\n"
    '{"title": str, "format": "1080x1920", "scenes": '
    '[{"text": str, "sub": str, "seconds": int, "style": str}]}\n'
    "Reglas: la última escena es SIEMPRE el llamado a la acción "
    "(WhatsApp/teléfono/ubicación). Texto principal máximo 8 "
    "palabras, secundario máximo 12. Estilo por escena: 'hook' "
    "(apertura), 'info' (datos), 'cta' (cierre). Tono cálido y "
    "humano, sin jerga de marketing."
)

# Paletas por rubro — inspiradas en la skill `taste`
PALETTES = {
    "food": {
        "bg": "#2B1D16", "accent": "#E8A33D", "text": "#FFF6EA",
        "sub": "#D9B98F", "name": "comida",
    },
    "bakery": {
        "bg": "#33261C", "accent": "#D9A05B", "text": "#FDF3E3",
        "sub": "#C9A06C", "name": "panadería",
    },
    "restaurant": {
        "bg": "#1F2A24", "accent": "#C96F4A", "text": "#F5EFE6",
        "sub": "#A8B5A5", "name": "restaurante",
    },
    "retail": {
        "bg": "#1B2430", "accent": "#4A90D9", "text": "#F0F4F8",
        "sub": "#93A4B8", "name": "tienda",
    },
    "clinic": {
        "bg": "#1E2B33", "accent": "#5BB8A6", "text": "#F0FAF7",
        "sub": "#9DB8C0", "name": "clínica",
    },
    "default": {
        "bg": "#1C2330", "accent": "#7C9EFF", "text": "#F2F5FA",
        "sub": "#9AA8BC", "name": "negocio",
    },
}

FOOD_KEYS = ("panadería", "panaderia", "restaurante", "comida", "taco",
             "burger", "pizza", "cafe", "café", "pastel", "postre",
             "arepa", "hamburguesa", "comida", "food", "bakery",
             "restaurant", "taquería", "heladería")
CLINIC_KEYS = ("clínica", "clinica", "dent", "médic", "medic", "doctor",
               "veterin", "estética", "farmacia")
RETAIL_KEYS = ("tienda", "retail", "ropa", "calzado", "ferreter", "market")


def _slug(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(c for c in norm if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return (slug or "video")[:60]


def _palette_for(instructions: str) -> dict[str, str]:
    low = instructions.lower()
    if any(k in low for k in CLINIC_KEYS):
        return PALETTES["clinic"]
    if any(k in low for k in RETAIL_KEYS):
        return PALETTES["retail"]
    if any(k in low for k in ("panadería", "panaderia", "pastel", "postre",
                              "bakery")):
        return PALETTES["bakery"]
    if any(k in low for k in FOOD_KEYS):
        return PALETTES["food"]
    return PALETTES["default"]


def _extract_json(raw: str) -> dict[str, Any] | None:
    """Extrae el primer objeto JSON balanceado del texto del LLM."""
    start = raw.find("{")
    if start < 0:
        return None
    depth = 0
    for i, ch in enumerate(raw[start:], start):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    data = json.loads(raw[start : i + 1])
                    if isinstance(data, dict) and data.get("scenes"):
                        return data
                except json.JSONDecodeError:
                    return None
    return None


class LumiereVideo:
    """Genera storyboards + HTML animado para videos de negocios."""

    def __init__(
        self,
        memory: MemoryStore,
        llm: LLMClient | None = None,
        export_dir: str | Path = "/app/exports/videos",
    ) -> None:
        self.memory = memory
        self.llm = llm
        self.export_dir = Path(export_dir)

    # ------------------------------------------------------------------
    # Pipeline
    # ------------------------------------------------------------------
    def generate_video(self, *, instructions: str) -> dict[str, Any]:
        storyboard = self._storyboard(instructions)
        html = self._build_html(storyboard, instructions)
        self.export_dir.mkdir(parents=True, exist_ok=True)
        slug = _slug(storyboard.get("title") or instructions)
        html_path = self.export_dir / f"{slug}.html"
        html_path.write_text(html, encoding="utf-8")
        duration = sum(
            int(s.get("seconds", 3)) for s in storyboard.get("scenes", [])
        )
        item_id = self.memory.save_content(
            kind="video_guion",
            topic=storyboard.get("title") or instructions[:80],
            body=json.dumps(
                {
                    "html": str(html_path),
                    "duration_s": duration,
                    "scenes": len(storyboard.get("scenes", [])),
                    "storyboard": storyboard,
                },
                ensure_ascii=False,
            ),
            status="pending_review",
        )
        return {
            "content_id": item_id,
            "html": str(html_path),
            "duration_s": duration,
            "title": storyboard.get("title", ""),
        }

    # ------------------------------------------------------------------
    # Storyboard
    # ------------------------------------------------------------------
    def _storyboard(self, instructions: str) -> dict[str, Any]:
        if self.llm is not None and self.llm.enabled:
            try:
                raw = asyncio.run(
                    self.llm.complete(
                        system=SYSTEM_PROMPT,
                        messages=[{"role": "user", "content": instructions}],
                        temperature=0.6,
                    )
                )
                data = _extract_json(raw)
                if data and self._valid(data):
                    return self._normalize(data)
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM de LUMIERE-VIDEO falló: %s", exc)
        return self._fallback_storyboard(instructions)

    @staticmethod
    def _valid(data: dict[str, Any]) -> bool:
        scenes = data.get("scenes")
        return isinstance(scenes, list) and 2 <= len(scenes) <= 8

    @staticmethod
    def _normalize(data: dict[str, Any]) -> dict[str, Any]:
        scenes = []
        for s in data["scenes"][:8]:
            try:
                seconds = max(2, min(6, int(s.get("seconds", 3))))
            except (TypeError, ValueError):
                seconds = 3
            scenes.append(
                {
                    "text": str(s.get("text", ""))[:80],
                    "sub": str(s.get("sub", ""))[:100],
                    "seconds": seconds,
                    "style": str(s.get("style", "info"))[:20],
                }
            )
        if scenes:
            scenes[-1]["style"] = "cta"
        return {
            "title": str(data.get("title", "Video"))[:120],
            "format": "1080x1920",
            "scenes": scenes,
        }

    @staticmethod
    def _fallback_storyboard(instructions: str) -> dict[str, Any]:
        brief = instructions.strip()[:60] or "tu negocio"
        return {
            "title": f"{brief} — Reel",
            "format": "1080x1920",
            "scenes": [
                {"text": brief, "sub": "Conócenos", "seconds": 3, "style": "hook"},
                {"text": "Calidad que se nota", "sub": "", "seconds": 3, "style": "info"},
                {"text": "Escríbenos por WhatsApp", "sub": "Agenda tu pedido hoy", "seconds": 4, "style": "cta"},
            ],
        }

    # ------------------------------------------------------------------
    # HTML animado
    # ------------------------------------------------------------------
    def _build_html(self, storyboard: dict[str, Any], instructions: str) -> str:
        pal = _palette_for(instructions)
        scenes = storyboard.get("scenes", [])
        title = storyboard.get("title", "Video")
        scenes_json = json.dumps(scenes, ensure_ascii=False)
        scenes_attr = scenes_json.replace("'", "&#39;")
        total_s = sum(int(s.get("seconds", 3)) for s in scenes) + 1
        return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{ width: 1080px; height: 1920px; overflow: hidden; }}
  body {{
    background: {pal['bg']};
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    color: {pal['text']};
  }}
  .scene {{
    position: absolute; inset: 0;
    display: flex; flex-direction: column;
    align-items: center; justify-content: center;
    padding: 120px 90px; text-align: center;
    opacity: 0; transform: translateY(40px);
  }}
  .scene.active {{
    animation: sceneIn .6s cubic-bezier(.22,1,.36,1) forwards;
  }}
  @keyframes sceneIn {{
    to {{ opacity: 1; transform: translateY(0); }}
  }}
  .scene.leaving {{
    animation: sceneOut .4s ease-in forwards;
  }}
  @keyframes sceneOut {{
    to {{ opacity: 0; transform: translateY(-40px); }}
  }}
  .text {{
    font-size: 84px; font-weight: 800; line-height: 1.15;
    letter-spacing: -1px; max-width: 900px;
  }}
  .text span {{
    display: inline-block; opacity: 0;
    transform: translateY(30px) scale(.96);
    animation: wordIn .55s cubic-bezier(.22,1,.36,1) forwards;
  }}
  @keyframes wordIn {{
    to {{ opacity: 1; transform: translateY(0) scale(1); }}
  }}
  .sub {{
    margin-top: 40px; font-size: 44px; font-weight: 500;
    color: {pal['sub']}; max-width: 800px; line-height: 1.3;
    opacity: 0; animation: wordIn .6s .5s cubic-bezier(.22,1,.36,1) forwards;
  }}
  .brand {{
    position: absolute; bottom: 90px; left: 0; right: 0;
    text-align: center; font-size: 36px; font-weight: 600;
    color: {pal['sub']}; letter-spacing: 3px; text-transform: uppercase;
  }}
  .accent-bar {{
    width: 140px; height: 10px; border-radius: 5px;
    background: {pal['accent']}; margin-bottom: 60px;
    animation: barGrow .7s .15s cubic-bezier(.22,1,.36,1) both;
  }}
  @keyframes barGrow {{
    from {{ transform: scaleX(0); }}
    to {{ transform: scaleX(1); }}
  }}
  .cta .text {{ color: {pal['accent']}; }}
  .cta .accent-bar {{ width: 220px; height: 14px; }}
  .glow {{
    position: absolute; border-radius: 50%;
    background: radial-gradient(circle, {pal['accent']}22 0%, transparent 70%);
    width: 900px; height: 900px; top: -200px; right: -200px;
  }}
</style>
</head>
<body data-duration="{total_s}" data-storyboard='{scenes_attr}'>
<div class="glow"></div>
<div id="stage"></div>
<div class="brand">{title}</div>
<script>
const SCENES = {scenes_json};
const stage = document.getElementById('stage');
let i = 0;
function showScene(idx) {{
  stage.innerHTML = '';
  const s = SCENES[idx];
  const el = document.createElement('div');
  el.className = 'scene ' + (s.style || 'info');
  window.__wi = 0;
  el.innerHTML =
    '<div class="accent-bar"></div>' +
    '<div class="text">' + s.text.split(' ').map(w =>
      '<span style="animation-delay:' + (window.__wi += 90) + 'ms">' + w + '</span>'
    ).join(' ') + '</div>' +
    (s.sub ? '<div class="sub">' + s.sub + '</div>' : '');
  stage.appendChild(el);
  requestAnimationFrame(() => el.classList.add('active'));
  setTimeout(() => {{
    el.classList.add('leaving');
    setTimeout(() => {{ idx++; if (idx < SCENES.length) showScene(idx); }}, 350);
  }}, s.seconds * 1000);
}}
showScene(0);
</script>
</body>
</html>"""

    # ------------------------------------------------------------------
    # Worker (agente "video" — encolado vía /tarea video ...)
    # ------------------------------------------------------------------
    def run_task(self, task_id: int) -> str:
        task = self.memory.get_task(task_id)
        if task is None:
            return f"La tarea #{task_id} no existe."
        if task["agent"] != "video":
            return f"La tarea #{task_id} no es de video."

        self.memory.update_task(task_id, status="running")
        try:
            payload = json.loads(task.get("payload_json") or "{}")
            instructions = str(payload.get("instructions") or "").strip()
            if not instructions:
                raise ValueError("Se necesita describir el negocio y el video")
            resultado = self.generate_video(instructions=instructions)
            resumen = {"generated": 1, "video": resultado, "needs_review": True}
        except Exception as exc:
            logger.exception("LUMIERE-VIDEO falló en la tarea #%s", task_id)
            self.memory.update_task(task_id, status="failed", error=str(exc)[:400])
            return f"LUMIERE-VIDEO no pudo generar el video: {exc}"

        self.memory.update_task(task_id, status="done", result=resumen)
        return (
            f"LUMIERE-VIDEO generó '{resultado['title']}' "
            f"({resultado['duration_s']}s) "
            f"→ {resultado['html']}. "
            "Pendiente de revisión; para renderizar a .webm usa "
            "tools/video-render en el host."
        )

    def process_pending(self, *, limit: int = 3) -> list[str]:
        tareas = [
            t
            for t in self.memory.list_tasks(status="pending", limit=50)
            if t["agent"] == "video"
        ][:limit]
        return [self.run_task(int(t["id"])) for t in tareas]
