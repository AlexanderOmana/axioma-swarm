"""Bucle ReAct (Reason -> Act -> Observe) genérico y auditable."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.llm import LLMClient

logger = logging.getLogger(__name__)

ToolHandler = Callable[[dict[str, Any]], Awaitable[Any]]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler

    def catalog_entry(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


@dataclass(frozen=True, slots=True)
class ReActResult:
    answer: str
    steps: int
    tools_used: tuple[str, ...] = field(default_factory=tuple)


class ReActEngine:
    def __init__(self, llm: LLMClient, *, max_steps: int = 6) -> None:
        self.llm = llm
        self.max_steps = max_steps

    async def run(
        self,
        *,
        user_message: str,
        system_prompt: str,
        tools: Sequence[ToolSpec],
        history: Sequence[dict[str, str]] = (),
    ) -> ReActResult:
        tool_map = {tool.name: tool for tool in tools}
        catalog = json.dumps(
            [tool.catalog_entry() for tool in tools],
            ensure_ascii=False,
            indent=2,
        )
        augmented_system = (
            f"{system_prompt.strip()}\n\n"
            "HERRAMIENTAS DISPONIBLES (JSON):\n"
            f"{catalog}\n\n"
            "Recuerda: responde SOLO con un objeto JSON válido en cada turno."
        )

        messages: list[dict[str, str]] = [
            *history,
            {"role": "user", "content": user_message},
        ]
        tools_used: list[str] = []

        for step in range(1, self.max_steps + 1):
            raw = await self.llm.complete(system=augmented_system, messages=messages)
            messages.append({"role": "assistant", "content": raw})
            parsed = self._parse(raw)
            if parsed is None:
                # El modelo ignoró el protocolo. Es preferible una respuesta
                # directa a un bucle infinito; queda registrado para ajustar.
                logger.warning("ReAct: respuesta no-JSON en paso %s", step)
                return ReActResult(answer=raw, steps=step, tools_used=tuple(tools_used))

            if "final_answer" in parsed:
                answer = str(parsed["final_answer"]).strip()
                if not answer:
                    answer = "No tengo una respuesta útil en este momento."
                return ReActResult(
                    answer=answer, steps=step, tools_used=tuple(tools_used)
                )

            action = parsed.get("action")
            action_input = parsed.get("action_input", {})
            if not isinstance(action, str) or not action:
                return ReActResult(
                    answer="El motor ReAct recibió una acción inválida.",
                    steps=step,
                    tools_used=tuple(tools_used),
                )
            if not isinstance(action_input, dict):
                action_input = {}

            tool = tool_map.get(action)
            if tool is None:
                observation = {
                    "error": f"Herramienta desconocida: {action}",
                    "available": sorted(tool_map),
                }
            else:
                tools_used.append(action)
                try:
                    result = await asyncio.wait_for(
                        tool.handler(action_input), timeout=30
                    )
                    observation = {"ok": True, "result": result}
                except TimeoutError:
                    observation = {
                        "ok": False,
                        "error": "La herramienta agotó el tiempo",
                    }
                except Exception as exc:  # la observación vuelve al LLM
                    logger.exception("Error ejecutando herramienta %s", action)
                    observation = {"ok": False, "error": str(exc)}

            messages.append(
                {
                    "role": "user",
                    "content": "OBSERVACIÓN DE LA HERRAMIENTA:\n"
                    + json.dumps(observation, ensure_ascii=False, default=str),
                }
            )

        return ReActResult(
            answer=(
                "Detuve el razonamiento para evitar un bucle: alcancé el máximo de "
                f"{self.max_steps} pasos. Revisa la tarea o dame una instrucción más concreta."
            ),
            steps=self.max_steps,
            tools_used=tuple(tools_used),
        )

    @staticmethod
    def _parse(raw: str) -> dict[str, Any] | None:
        text = raw.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines:
                lines = lines[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()

        decoder = json.JSONDecoder()
        for index, char in enumerate(text):
            if char != "{":
                continue
            try:
                value, _ = decoder.raw_decode(text[index:])
            except json.JSONDecodeError:
                continue
            return value if isinstance(value, dict) else None
        return None
