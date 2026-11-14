"""Frontera de WhatsApp. En Fase 1 no existe envío real.

Este módulo demuestra la regla de diseño: el gateway SOLO acepta una
AuthorizationDecision emitida por WhatsAppGuard. Aunque llegue un número
manualmente, sin allowed=True no se envía nada.
"""

from __future__ import annotations

from typing import Protocol

from core.models import AuthorizationDecision
from core.security import OutreachBlocked


class WhatsAppGateway(Protocol):
    async def send_text(self, authorization: AuthorizationDecision, body: str) -> str:
        """Implementación futura de HERMES (Meta Cloud API o puente autorizado)."""
        ...


class DisabledWhatsAppGateway:
    """Proveedor activo en Fase 1: bloquea todo salvo simulación autorizada."""

    def __init__(self, *, dry_run: bool = True) -> None:
        self.dry_run = dry_run

    async def send_text(self, authorization: AuthorizationDecision, body: str) -> str:
        if not authorization.allowed:
            raise OutreachBlocked(
                f"WhatsApp bloqueado por el guardián: {authorization.reason}"
            )
        if not self.dry_run:
            raise RuntimeError(
                "WhatsApp sigue deshabilitado. HERMES implementará el proveedor "
                "en una fase posterior."
            )
        return (
            f"[DRY-RUN] mensaje simulado a {authorization.phone} "
            f"({len(body)} caracteres). No se contactó a nadie."
        )
