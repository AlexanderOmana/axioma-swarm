from __future__ import annotations

import pytest

from core.memory import MemoryStore
from core.security import (
    InvalidPhoneError,
    OutreachBlocked,
    WhatsAppGuard,
    normalize_phone,
)


def test_normalize_phone() -> None:
    assert normalize_phone("+58 412-000-0001") == "+584120000001"
    assert normalize_phone("00584120000001") == "+584120000001"
    with pytest.raises(InvalidPhoneError):
        normalize_phone("04120000001")
    with pytest.raises(InvalidPhoneError):
        normalize_phone("+000000")


def test_unknown_phone_is_denied(memory: MemoryStore) -> None:
    decision = WhatsAppGuard(memory).authorize("+584129999999")
    assert decision.allowed is False
    assert decision.reason == "not_registered"


def test_prospect_without_opt_in_is_denied(memory: MemoryStore, prospect) -> None:
    decision = WhatsAppGuard(memory).authorize(prospect.phone_e164)
    assert decision.allowed is False
    assert decision.reason == "no_opt_in"


def test_prospect_with_opt_in_is_allowed(memory: MemoryStore, prospect) -> None:
    memory.set_whatsapp_opt_in(prospect.phone_e164, True, consent_source="test_consent")
    decision = WhatsAppGuard(memory).authorize(prospect.phone_e164)
    assert decision.allowed is True
    assert decision.reason == "authorized_prospect"


def test_personal_contact_is_never_allowed(memory: MemoryStore, prospect) -> None:
    memory.set_whatsapp_opt_in(prospect.phone_e164, True, consent_source="test_consent")
    memory.set_prospect_status(prospect.phone_e164, "personal")
    decision = WhatsAppGuard(memory).authorize(prospect.phone_e164)
    assert decision.allowed is False
    assert decision.reason == "not_a_prospect"


def test_owner_number_is_denied(memory: MemoryStore) -> None:
    memory.register_prospect(
        business_name="Número del dueño",
        phone="+584140000000",
        source="test",
    )
    memory.set_whatsapp_opt_in("+584140000000", True, consent_source="test_consent")
    decision = WhatsAppGuard(memory).authorize("+584140000000")
    assert decision.allowed is False
    assert decision.reason == "owner_number"


def test_assert_authorized_raises(memory: MemoryStore, prospect) -> None:
    with pytest.raises(OutreachBlocked):
        WhatsAppGuard(memory).assert_authorized(prospect.phone_e164)


def test_guard_writes_audit(memory: MemoryStore, prospect) -> None:
    WhatsAppGuard(memory).authorize(prospect.phone_e164)
    audit = memory.recent_audit()
    assert audit[0]["action"] == "whatsapp_authorization"
    assert audit[0]["decision"] == "denied"
