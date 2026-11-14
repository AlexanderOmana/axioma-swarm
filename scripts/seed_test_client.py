"""Registra un cliente de prueba y demuestra el bloqueo del guardián."""

from __future__ import annotations

from config.settings import Settings
from core.database import Database
from core.identity import owner_identity_from_settings
from core.memory import MemoryStore
from core.security import WhatsAppGuard, mask_phone

TEST_CLIENT = {
    "business_name": "Clínica Dental Sonrisa (DEMO)",
    "contact_name": "Dra. María Pérez (ficticia)",
    "phone": "+584120000000",
    "email": "demo@example.invalid",
    "sector": "Odontología",
    "city": "Caracas",
    "instagram": "@sonrisa_demo",
    "source": "seed_phase1",
    "digital_gap": "Web anticuada, sin reservas online ni política de privacidad.",
    "notes": (
        "Cliente de prueba de Fase 1. Teléfono y persona ficticios. "
        "NO contactar: sin opt-in."
    ),
}


def main() -> int:
    settings = Settings()
    memory = MemoryStore(Database(settings.database_path))
    memory.initialize()
    memory.seed_identity(owner_identity_from_settings(settings))
    prospect = memory.register_prospect(**TEST_CLIENT)
    guard = WhatsAppGuard(memory)
    decision = guard.authorize(prospect.phone_e164, actor="seed_script", purpose="demo")
    print(f"Cliente de prueba: {prospect.business_name} (#{prospect.id})")
    print(f"Teléfono: {prospect.phone_e164} ({mask_phone(prospect.phone_e164)})")
    print(f"Estatus: {prospect.status} | opt-in: {prospect.whatsapp_opt_in}")
    print(
        f"Guardián WhatsApp: {'AUTORIZADO' if decision.allowed else 'BLOQUEADO'} "
        f"({decision.reason})"
    )
    print(
        "\nPara simular consentimiento y probar el guardián desde NEXUS:\n"
        f"  python -m agents.nexus_core --cli\n"
        f"  > /autorizar {prospect.phone_e164}\n"
        f"  > /verificar {prospect.phone_e164}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
