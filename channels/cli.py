"""Consola local para desarrollo y pruebas sin Telegram."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agents.nexus_core import NexusCore


class CLIChannel:
    def __init__(self, nexus: NexusCore) -> None:
        self.nexus = nexus

    async def run(self) -> None:
        print(self._banner())
        print(self.nexus.status_text())
        print("\nEscribe /ayuda para ver comandos. Ctrl+C para salir.\n")
        while True:
            try:
                text = await asyncio.to_thread(input, "Tú > ")
            except EOFError:
                print("\nFin de entrada. NEXUS apagado.")
                return
            if text.strip().lower() in ("salir", "exit", "quit"):
                print("NEXUS apagado.")
                return
            answer = await self.nexus.handle_owner_message(text, channel="cli")
            print(f"\nNEXUS > {answer}\n")

    @staticmethod
    def _banner() -> str:
        return (
            "==============================================\n"
            " AXIOMA SWARM — NEXUS (Fase 1)\n"
            "=============================================="
        )
