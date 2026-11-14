from __future__ import annotations

from core.memory import MemoryStore


def test_identity_is_persisted(memory: MemoryStore) -> None:
    identity = memory.get_identity()
    assert identity is not None
    assert identity.full_name == "Alexander Omaña"
    assert "IA" in identity.skills


def test_register_prospect_normalizes_phone(memory: MemoryStore) -> None:
    prospect = memory.register_prospect(
        business_name="Clínica Demo",
        phone="+58 412-000-0002",
        source="test",
    )
    assert prospect.phone_e164 == "+584120000002"
    assert prospect.status == "prospect"
    assert prospect.whatsapp_opt_in is False


def test_re_register_preserves_consent(memory: MemoryStore, prospect) -> None:
    memory.set_whatsapp_opt_in(prospect.phone_e164, True, consent_source="test_consent")
    updated = memory.register_prospect(
        business_name="Negocio Demo Actualizado",
        phone=prospect.phone_e164,
        notes="Nueva nota",
    )
    assert updated.business_name == "Negocio Demo Actualizado"
    assert updated.whatsapp_opt_in is True
    assert updated.consent_source == "test_consent"


def test_authorized_view_requires_opt_in(memory: MemoryStore, prospect) -> None:
    assert memory.is_whatsapp_authorized(prospect.phone_e164) is False
    memory.set_whatsapp_opt_in(prospect.phone_e164, True, consent_source="test_consent")
    assert memory.is_whatsapp_authorized(prospect.phone_e164) is True


def test_messages_and_tasks(memory: MemoryStore, prospect) -> None:
    memory.record_message(channel="telegram", direction="inbound", body="hola")
    memory.record_message(channel="telegram", direction="outbound", body="listo")
    recent = memory.recent_messages(channel="telegram")
    assert [item["body"] for item in recent] == ["hola", "listo"]

    task_id = memory.create_task(
        agent="argo",
        task_type="search_leads",
        payload={"query": "dentistas Caracas"},
        prospect_phone=prospect.phone_e164,
    )
    tasks = memory.list_tasks(status="pending")
    assert tasks[0]["id"] == task_id
    assert tasks[0]["agent"] == "argo"


def test_stats(memory: MemoryStore, prospect) -> None:
    stats = memory.stats()
    assert stats["prospects_by_status"]["prospect"] == 1
    assert stats["whatsapp_authorized"] == 0
    assert stats["messages"] == 0
