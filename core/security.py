"""Guardia de seguridad para cualquier salida por WhatsApp.

Regla de oro:
    HERMES jamás puede escribir a un contacto personal.
    Solo puede escribir a teléfonos registrados en prospects con
    status='prospect', opt-in explícito y sin marca do_not_contact.

Este módulo no envía mensajes: autoriza o bloquea. El gateway de WhatsApp
debe exigir una AuthorizationDecision.allowed=True antes de tocar la API.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from core.models import AuthorizationDecision, Prospect

if TYPE_CHECKING:
    from core.memory import MemoryStore

E164_PATTERN = re.compile(r"^\+[1-9]\d{7,14}$")


class InvalidPhoneError(ValueError):
    pass


class OutreachBlocked(PermissionError):
    """Se lanza cuando una operación de outreach no está autorizada."""


def normalize_phone(raw_phone: str) -> str:
    """Normaliza a E.164 estricto. No adivina códigos de país.

    Acepta '+58 412-000-0000' o '00584120000000'. Rechaza números locales
    ambiguos sin prefijo internacional.
    """
    if raw_phone is None:
        raise InvalidPhoneError("Teléfono vacío")
    compact = re.sub(r"[\s\-().]", "", str(raw_phone).strip())
    if compact.startswith("00"):
        compact = "+" + compact[2:]
    if compact.count("+") != 1 or not compact.startswith("+"):
        raise InvalidPhoneError(
            "Usa formato internacional E.164, por ejemplo +584120000000"
        )
    if not E164_PATTERN.fullmatch(compact):
        raise InvalidPhoneError("El teléfono no cumple E.164 (+ y 8-15 dígitos)")
    return compact


def mask_phone(phone: str) -> str:
    if len(phone) <= 7:
        return "*" * len(phone)
    return f"{phone[:3]}{'*' * (len(phone) - 7)}{phone[-4:]}"


class WhatsAppGuard:
    """Única autoridad para decidir si se puede contactar a un número."""

    def __init__(self, memory: MemoryStore) -> None:
        self.memory = memory

    def authorize(
        self,
        raw_phone: str,
        *,
        actor: str = "hermes",
        purpose: str = "outreach",
    ) -> AuthorizationDecision:
        try:
            phone = normalize_phone(raw_phone)
        except InvalidPhoneError:
            decision = AuthorizationDecision(
                allowed=False, reason="invalid_phone", phone=str(raw_phone)
            )
            self._audit(actor, purpose, decision)
            return decision

        prospect = self.memory.find_prospect(phone)
        owner = self.memory.get_identity()

        if owner and owner.phone:
            try:
                if normalize_phone(owner.phone) == phone:
                    decision = AuthorizationDecision(
                        allowed=False,
                        reason="owner_number",
                        phone=phone,
                        prospect=prospect,
                    )
                    self._audit(actor, purpose, decision)
                    return decision
            except InvalidPhoneError:
                # Un teléfono de propietario mal configurado no debe romper el guard.
                pass

        if prospect is None:
            decision = AuthorizationDecision(
                allowed=False, reason="not_registered", phone=phone
            )
            self._audit(actor, purpose, decision)
            return decision

        if prospect.status != "prospect":
            decision = AuthorizationDecision(
                allowed=False, reason="not_a_prospect", phone=phone, prospect=prospect
            )
            self._audit(actor, purpose, decision)
            return decision

        if prospect.do_not_contact:
            decision = AuthorizationDecision(
                allowed=False, reason="do_not_contact", phone=phone, prospect=prospect
            )
            self._audit(actor, purpose, decision)
            return decision

        if not prospect.whatsapp_opt_in:
            decision = AuthorizationDecision(
                allowed=False, reason="no_opt_in", phone=phone, prospect=prospect
            )
            self._audit(actor, purpose, decision)
            return decision

        if not self.memory.is_whatsapp_authorized(phone):
            decision = AuthorizationDecision(
                allowed=False, reason="view_rejected", phone=phone, prospect=prospect
            )
            self._audit(actor, purpose, decision)
            return decision

        decision = AuthorizationDecision(
            allowed=True, reason="authorized_prospect", phone=phone, prospect=prospect
        )
        self._audit(actor, purpose, decision)
        return decision

    def assert_authorized(
        self, raw_phone: str, *, actor: str = "hermes", purpose: str = "outreach"
    ) -> AuthorizationDecision:
        decision = self.authorize(raw_phone, actor=actor, purpose=purpose)
        if not decision.allowed:
            raise OutreachBlocked(
                f"Envío bloqueado para {mask_phone(decision.phone)}: {decision.reason}"
            )
        return decision

    def _audit(self, actor: str, purpose: str, decision: AuthorizationDecision) -> None:
        details: dict[str, Any] = {
            "purpose": purpose,
            "reason": decision.reason,
            "phone_masked": mask_phone(decision.phone),
        }
        if decision.prospect is not None:
            details["prospect_id"] = decision.prospect.id
            details["prospect_status"] = decision.prospect.status
            details["whatsapp_opt_in"] = decision.prospect.whatsapp_opt_in
        self.memory.audit(
            actor=actor,
            action="whatsapp_authorization",
            target_type="phone",
            target_id=mask_phone(decision.phone),
            decision="allowed" if decision.allowed else "denied",
            details=details,
        )


def authorize_or_raise(
    guard: WhatsAppGuard,
    phone: str,
    *,
    actor: str = "hermes",
    purpose: str = "outreach",
) -> Prospect:
    decision = guard.assert_authorized(phone, actor=actor, purpose=purpose)
    if decision.prospect is None:  # defensa; nunca debería ocurrir
        raise OutreachBlocked("Autorización sin prospecto asociado")
    return decision.prospect
