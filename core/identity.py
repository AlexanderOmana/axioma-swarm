"""Construcción de la identidad inicial del propietario."""

from __future__ import annotations

from config.settings import Settings
from core.models import OwnerIdentity


def owner_identity_from_settings(settings: Settings) -> OwnerIdentity:
    return OwnerIdentity(
        full_name=settings.owner_full_name,
        role=settings.owner_role,
        company=settings.owner_company,
        location=settings.owner_location,
        email=settings.owner_email,
        phone=settings.owner_phone,
        website=settings.owner_website,
        bio=settings.owner_bio,
        skills=settings.owner_skills_list,
        services=settings.owner_services_list,
    )
