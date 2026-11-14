"""Modelos de dominio compartidos por NEXUS y el resto del enjambre."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class OwnerIdentity:
    full_name: str
    role: str
    company: str
    location: str
    email: str
    phone: str
    website: str
    bio: str
    skills: tuple[str, ...]
    services: tuple[str, ...]

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> OwnerIdentity:
        import json

        return cls(
            full_name=row["full_name"],
            role=row["role"] or "",
            company=row["company"] or "",
            location=row["location"] or "",
            email=row["email"] or "",
            phone=row["phone"] or "",
            website=row["website"] or "",
            bio=row["bio"] or "",
            skills=tuple(json.loads(row["skills_json"] or "[]")),
            services=tuple(json.loads(row["services_json"] or "[]")),
        )

    def prompt_block(self) -> str:
        skills = ", ".join(self.skills) if self.skills else "no especificadas"
        services = ", ".join(self.services) if self.services else "no especificados"
        return (
            f"- Nombre: {self.full_name}\n"
            f"- Cargo: {self.role}\n"
            f"- Organización: {self.company}\n"
            f"- Ubicación: {self.location}\n"
            f"- Bio: {self.bio}\n"
            f"- Habilidades: {skills}\n"
            f"- Servicios que vende: {services}\n"
            f"- Email: {self.email or 'no configurado'}\n"
            f"- Teléfono: {self.phone or 'no configurado'}\n"
            f"- Web: {self.website or 'no configurada'}"
        )


@dataclass(frozen=True, slots=True)
class Prospect:
    id: int
    business_name: str
    contact_name: str | None
    phone_e164: str
    email: str | None
    sector: str | None
    city: str | None
    website: str | None
    instagram: str | None
    source: str
    status: str
    stage: str
    digital_gap: str | None
    notes: str | None
    whatsapp_opt_in: bool
    consent_source: str | None
    do_not_contact: bool
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "business_name": self.business_name,
            "contact_name": self.contact_name,
            "phone_e164": self.phone_e164,
            "email": self.email,
            "sector": self.sector,
            "city": self.city,
            "website": self.website,
            "instagram": self.instagram,
            "source": self.source,
            "status": self.status,
            "stage": self.stage,
            "digital_gap": self.digital_gap,
            "notes": self.notes,
            "whatsapp_opt_in": self.whatsapp_opt_in,
            "consent_source": self.consent_source,
            "do_not_contact": self.do_not_contact,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class AuthorizationDecision:
    """Resultado auditable del guardián de WhatsApp."""

    allowed: bool
    reason: str
    phone: str
    prospect: Prospect | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "phone": self.phone,
            "prospect": self.prospect.to_dict() if self.prospect else None,
        }
