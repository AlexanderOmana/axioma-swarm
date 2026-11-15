"""Capa de memoria y operaciones de negocio sobre SQLite."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from core.database import Database
from core.models import OwnerIdentity, Prospect
from core.security import normalize_phone

AGENTS = ("nexus", "argo", "lumin", "themis", "lumiere", "hermes")
PROSPECT_STATUSES = ("prospect", "customer", "personal", "discarded")
MESSAGE_CHANNELS = ("telegram", "whatsapp", "cli", "system")


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class MemoryStore:
    """Cerebro local. Todo dato operativo del enjambre pasa por aquí."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def initialize(self) -> None:
        self.database.initialize()

    # ------------------------------------------------------------------
    # Identidad
    # ------------------------------------------------------------------
    def seed_identity(
        self, identity: OwnerIdentity, *, overwrite: bool = False
    ) -> None:
        now = utc_now()
        values = (
            identity.full_name,
            identity.role,
            identity.company,
            identity.location,
            identity.email,
            identity.phone,
            identity.website,
            identity.bio,
            _json(list(identity.skills)),
            _json(list(identity.services)),
            now,
            now,
        )
        with self.database.connection() as connection:
            if overwrite:
                connection.execute(
                    """
                    INSERT INTO owner_profile (
                        id, full_name, role, company, location, email, phone,
                        website, bio, skills_json, services_json, created_at, updated_at
                    ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        full_name = excluded.full_name,
                        role = excluded.role,
                        company = excluded.company,
                        location = excluded.location,
                        email = excluded.email,
                        phone = excluded.phone,
                        website = excluded.website,
                        bio = excluded.bio,
                        skills_json = excluded.skills_json,
                        services_json = excluded.services_json,
                        updated_at = excluded.updated_at
                    """,
                    values,
                )
            else:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO owner_profile (
                        id, full_name, role, company, location, email, phone,
                        website, bio, skills_json, services_json, created_at, updated_at
                    ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values,
                )

    def get_identity(self) -> OwnerIdentity | None:
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM owner_profile WHERE id = 1"
            ).fetchone()
        return OwnerIdentity.from_row(row) if row else None

    # ------------------------------------------------------------------
    # Prospectos
    # ------------------------------------------------------------------
    def register_prospect(
        self,
        *,
        business_name: str,
        phone: str,
        contact_name: str | None = None,
        email: str | None = None,
        sector: str | None = None,
        city: str | None = None,
        website: str | None = None,
        instagram: str | None = None,
        source: str = "manual",
        digital_gap: str | None = None,
        notes: str | None = None,
    ) -> Prospect:
        """Alta idempotente. Nunca concede opt-in de WhatsApp."""
        clean_name = business_name.strip()
        if not clean_name:
            raise ValueError("business_name es obligatorio")
        phone_e164 = normalize_phone(phone)
        now = utc_now()

        with self.database.connection() as connection:
            connection.execute(
                """
                INSERT INTO prospects (
                    business_name, contact_name, phone_e164, email, sector,
                    city, website, instagram, source, status, stage,
                    digital_gap, notes, whatsapp_opt_in, do_not_contact,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'prospect', 'new', ?, ?, 0, 0, ?, ?)
                ON CONFLICT(phone_e164) DO UPDATE SET
                    business_name = excluded.business_name,
                    contact_name = COALESCE(excluded.contact_name, prospects.contact_name),
                    email = COALESCE(excluded.email, prospects.email),
                    sector = COALESCE(excluded.sector, prospects.sector),
                    city = COALESCE(excluded.city, prospects.city),
                    website = COALESCE(excluded.website, prospects.website),
                    instagram = COALESCE(excluded.instagram, prospects.instagram),
                    digital_gap = COALESCE(excluded.digital_gap, prospects.digital_gap),
                    notes = COALESCE(excluded.notes, prospects.notes),
                    updated_at = excluded.updated_at
                """,
                (
                    clean_name,
                    contact_name,
                    phone_e164,
                    email,
                    sector,
                    city,
                    website,
                    instagram,
                    source,
                    digital_gap,
                    notes,
                    now,
                    now,
                ),
            )
        prospect = self.find_prospect(phone_e164)
        if prospect is None:
            raise RuntimeError("No se pudo recuperar el prospecto recién registrado")
        return prospect

    def save_raw_lead(
        self,
        *,
        name: str,
        sector: str | None = None,
        city: str | None = None,
        zone: str | None = None,
        lat: float | None = None,
        lon: float | None = None,
        phone_raw: str | None = None,
        website: str | None = None,
        instagram: str | None = None,
        source: str = "argo",
        source_ref: str | None = None,
    ) -> None:
        """Guarda un lead crudo (sin teléfono validable) sin duplicar."""
        clean = name.strip()
        if not clean:
            return
        with self.database.connection() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO raw_leads (
                    name, sector, city, zone, lat, lon, phone_raw,
                    website, instagram, source, source_ref, found_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean, sector, city, zone, lat, lon, phone_raw,
                    website, instagram, source, source_ref, utc_now(),
                ),
            )

    def count_raw_leads(self) -> int:
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS n FROM raw_leads"
            ).fetchone()
        return int(row["n"]) if row else 0

    def list_raw_leads(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self.database.connection() as connection:
            rows = connection.execute(
                """
                SELECT id, name, sector, city, zone, lat, lon, phone_raw,
                       website, instagram, source_ref
                FROM raw_leads ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_raw_lead(self, lead_id: int) -> None:
        """Elimina un lead crudo ya promovido a prospecto."""
        with self.database.connection() as connection:
            connection.execute("DELETE FROM raw_leads WHERE id = ?", (lead_id,))

    # ------------------------------------------------------------------
    # Auditorías de sitios (LUMIN)
    # ------------------------------------------------------------------
    def save_site_audit(
        self,
        *,
        prospect_id: int,
        url: str,
        http_status: int | None = None,
        final_url: str | None = None,
        ssl_ok: bool | None = None,
        ssl_days_left: int | None = None,
        response_ms: int | None = None,
        mobile_ok: bool | None = None,
        security_score: int | None = None,
        relevance_score: int | None = None,
        hijacked: bool = False,
        findings: dict[str, Any] | None = None,
        ai_summary: str | None = None,
        score: int | None = None,
    ) -> int:
        """Guarda una auditoría pasiva de la web de un prospecto."""
        with self.database.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO site_audits (
                    prospect_id, url, http_status, final_url, ssl_ok,
                    ssl_days_left, response_ms, mobile_ok, security_score,
                    relevance_score, hijacked, findings_json, ai_summary,
                    score, audited_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    prospect_id, url, http_status, final_url,
                    None if ssl_ok is None else int(ssl_ok),
                    ssl_days_left, response_ms,
                    None if mobile_ok is None else int(mobile_ok),
                    security_score, relevance_score, int(hijacked),
                    json.dumps(findings or {}, ensure_ascii=False),
                    ai_summary, score, utc_now(),
                ),
            )
            return int(cursor.lastrowid)

    def latest_audit(self, prospect_id: int) -> dict[str, Any] | None:
        with self.database.connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM site_audits
                WHERE prospect_id = ? ORDER BY id DESC LIMIT 1
                """,
                (prospect_id,),
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        try:
            data["findings"] = json.loads(data.pop("findings_json") or "{}")
        except (TypeError, ValueError):
            data["findings"] = {}
        return data

    def list_audits(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self.database.connection() as connection:
            rows = connection.execute(
                """
                SELECT a.*, p.business_name, p.phone_e164, p.website
                FROM site_audits a
                JOIN prospects p ON p.id = a.prospect_id
                ORDER BY a.id DESC LIMIT ?
                """,
                (max(1, min(limit, 200)),),
            ).fetchall()
        salida = []
        for row in rows:
            data = dict(row)
            try:
                data["findings"] = json.loads(data.pop("findings_json") or "{}")
            except (TypeError, ValueError):
                data["findings"] = {}
            salida.append(data)
        return salida

    # ------------------------------------------------------------------
    # THEMIS — documentos (propuestas, contratos, NDAs)
    # ------------------------------------------------------------------
    def save_document(
        self,
        *,
        doc_type: str,
        title: str,
        body_md: str,
        prospect_id: int | None = None,
        status: str = "pending_review",
    ) -> int:
        with self.database.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO documents
                    (doc_type, title, prospect_id, body_md, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (doc_type, title, prospect_id, body_md, status, utc_now()),
            )
            return int(cursor.lastrowid)

    def list_documents(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT d.*, p.business_name FROM documents d LEFT JOIN prospects p ON p.id = d.prospect_id"
        params: list[Any] = []
        if status:
            sql += " WHERE d.status = ?"
            params.append(status)
        sql += " ORDER BY d.id DESC LIMIT ?"
        params.append(max(1, min(limit, 200)))
        with self.database.connection() as connection:
            return [dict(r) for r in connection.execute(sql, params).fetchall()]

    def update_document_status(self, doc_id: int, status: str) -> None:
        with self.database.connection() as connection:
            connection.execute(
                "UPDATE documents SET status = ?, reviewed_at = ? WHERE id = ?",
                (status, utc_now(), doc_id),
            )

    # ------------------------------------------------------------------
    # LUMIERE — contenido (posts, captions, pitches)
    # ------------------------------------------------------------------
    def save_content(
        self,
        *,
        kind: str,
        body: str,
        topic: str | None = None,
        status: str = "pending_review",
    ) -> int:
        with self.database.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO content_items (kind, topic, body, status, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (kind, topic, body, status, utc_now()),
            )
            return int(cursor.lastrowid)

    def list_content(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT * FROM content_items"
        params: list[Any] = []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(limit, 200)))
        with self.database.connection() as connection:
            return [dict(r) for r in connection.execute(sql, params).fetchall()]

    def update_content_status(self, item_id: int, status: str) -> None:
        with self.database.connection() as connection:
            connection.execute(
                "UPDATE content_items SET status = ?, reviewed_at = ? WHERE id = ?",
                (status, utc_now(), item_id),
            )

    # ------------------------------------------------------------------
    # HERMES — borradores de outreach (nunca envío automático)
    # ------------------------------------------------------------------
    def save_outreach_draft(
        self,
        *,
        prospect_id: int,
        body: str,
        channel: str = "whatsapp",
        guard_decision: str = "denied:unknown",
        status: str = "pending_approval",
    ) -> int:
        with self.database.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO outreach_drafts
                    (prospect_id, channel, body, guard_decision, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (prospect_id, channel, body, guard_decision, status, utc_now()),
            )
            return int(cursor.lastrowid)

    def list_outreach_drafts(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = """
            SELECT o.*, p.business_name, p.phone_e164
            FROM outreach_drafts o
            JOIN prospects p ON p.id = o.prospect_id
        """
        params: list[Any] = []
        if status:
            sql += " WHERE o.status = ?"
            params.append(status)
        sql += " ORDER BY o.id DESC LIMIT ?"
        params.append(max(1, min(limit, 200)))
        with self.database.connection() as connection:
            return [dict(r) for r in connection.execute(sql, params).fetchall()]

    def update_outreach_status(self, draft_id: int, status: str) -> None:
        with self.database.connection() as connection:
            connection.execute(
                "UPDATE outreach_drafts SET status = ?, reviewed_at = ? WHERE id = ?",
                (status, utc_now(), draft_id),
            )

    def find_prospect(self, phone: str) -> Prospect | None:
        try:
            phone_e164 = normalize_phone(phone)
        except ValueError:
            return None
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM prospects WHERE phone_e164 = ?", (phone_e164,)
            ).fetchone()
        return self._row_to_prospect(row) if row else None

    def list_prospects(self, limit: int = 20) -> list[Prospect]:
        safe_limit = max(1, min(int(limit), 100))
        with self.database.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM prospects ORDER BY updated_at DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        return [self._row_to_prospect(row) for row in rows]

    def set_whatsapp_opt_in(
        self, phone: str, enabled: bool, *, consent_source: str
    ) -> Prospect:
        """Solo el propietario debe ejecutar esto, con una fuente de consentimiento."""
        if enabled and not consent_source.strip():
            raise ValueError("El opt-in exige una fuente de consentimiento")
        prospect = self.find_prospect(phone)
        if prospect is None:
            raise LookupError(f"Prospecto no registrado: {phone}")
        now = utc_now()
        with self.database.connection() as connection:
            connection.execute(
                """
                UPDATE prospects
                SET whatsapp_opt_in = ?, consent_source = ?, updated_at = ?
                WHERE id = ?
                """,
                (1 if enabled else 0, consent_source.strip(), now, prospect.id),
            )
        updated = self.find_prospect(phone)
        if updated is None:
            raise RuntimeError("Prospecto desapareció tras actualizar opt-in")
        return updated

    def set_prospect_status(self, phone: str, status: str) -> Prospect:
        if status not in PROSPECT_STATUSES:
            raise ValueError(f"Estatus inválido: {status}")
        prospect = self.find_prospect(phone)
        if prospect is None:
            raise LookupError(f"Prospecto no registrado: {phone}")
        with self.database.connection() as connection:
            connection.execute(
                "UPDATE prospects SET status = ?, updated_at = ? WHERE id = ?",
                (status, utc_now(), prospect.id),
            )
        updated = self.find_prospect(phone)
        if updated is None:
            raise RuntimeError("Prospecto desapareció tras actualizar estatus")
        return updated

    def is_whatsapp_authorized(self, phone: str) -> bool:
        try:
            phone_e164 = normalize_phone(phone)
        except ValueError:
            return False
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM v_whatsapp_authorized WHERE phone_e164 = ?",
                (phone_e164,),
            ).fetchone()
        return row is not None

    # ------------------------------------------------------------------
    # Conversaciones
    # ------------------------------------------------------------------
    def record_message(
        self,
        *,
        channel: str,
        direction: str,
        body: str,
        prospect_id: int | None = None,
        external_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> int:
        if channel not in MESSAGE_CHANNELS:
            raise ValueError(f"Canal inválido: {channel}")
        if direction not in ("inbound", "outbound", "internal"):
            raise ValueError(f"Dirección inválida: {direction}")
        if not body.strip():
            raise ValueError("El mensaje está vacío")
        with self.database.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO messages (
                    prospect_id, channel, direction, body,
                    external_id, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    prospect_id,
                    channel,
                    direction,
                    body.strip(),
                    external_id,
                    _json(dict(metadata or {})),
                    utc_now(),
                ),
            )
            return int(cursor.lastrowid)

    def recent_messages(self, *, channel: str, limit: int = 8) -> list[dict[str, Any]]:
        if channel not in MESSAGE_CHANNELS:
            raise ValueError(f"Canal inválido: {channel}")
        safe_limit = max(1, min(int(limit), 50))
        with self.database.connection() as connection:
            rows = connection.execute(
                """
                SELECT id, channel, direction, body, prospect_id, created_at
                FROM messages
                WHERE channel = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (channel, safe_limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    # ------------------------------------------------------------------
    # Tareas (cola para Argo, Lumin, Themis, Lumiere y Hermes)
    # ------------------------------------------------------------------
    def create_task(
        self,
        *,
        agent: str,
        task_type: str,
        payload: Mapping[str, Any] | None = None,
        prospect_phone: str | None = None,
        parent_id: int | None = None,
    ) -> int:
        if agent not in AGENTS:
            raise ValueError(f"Agente inválido: {agent}")
        prospect = self.find_prospect(prospect_phone) if prospect_phone else None
        if prospect_phone and prospect is None:
            raise LookupError(f"Prospecto no registrado: {prospect_phone}")
        with self.database.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO agent_tasks (
                    agent, task_type, prospect_id, payload_json,
                    status, parent_id, created_at
                ) VALUES (?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    agent,
                    task_type,
                    prospect.id if prospect else None,
                    _json(dict(payload or {})),
                    parent_id,
                    utc_now(),
                ),
            )
            return int(cursor.lastrowid)

    def get_task(self, task_id: int) -> dict[str, Any] | None:
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM agent_tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return dict(row) if row else None

    def update_task(
        self,
        task_id: int,
        *,
        status: str,
        result: Mapping[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        """Actualiza el estado de una tarea. 'running' marca started_at;
        'done'/'failed'/'blocked' marcan completed_at."""
        valid = ("pending", "running", "done", "failed", "blocked")
        if status not in valid:
            raise ValueError(f"Estado de tarea inválido: {status}")
        now = utc_now()
        with self.database.connection() as connection:
            connection.execute(
                """
                UPDATE agent_tasks
                SET status = ?,
                    result_json = COALESCE(?, result_json),
                    error = COALESCE(?, error),
                    started_at = CASE WHEN ? = 'running' THEN ? ELSE started_at END,
                    completed_at = CASE
                        WHEN ? IN ('done', 'failed', 'blocked') THEN ?
                        ELSE completed_at
                    END
                WHERE id = ?
                """,
                (
                    status,
                    _json(dict(result)) if result is not None else None,
                    error,
                    status,
                    now,
                    status,
                    now,
                    task_id,
                ),
            )

    def list_tasks(
        self, *, status: str | None = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 100))
        with self.database.connection() as connection:
            if status:
                rows = connection.execute(
                    """
                    SELECT * FROM agent_tasks WHERE status = ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (status, safe_limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM agent_tasks ORDER BY id DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Auditoría y memoria clave-valor
    # ------------------------------------------------------------------
    def audit(
        self,
        *,
        actor: str,
        action: str,
        decision: str,
        target_type: str | None = None,
        target_id: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        if decision not in ("allowed", "denied", "info"):
            raise ValueError(f"Decisión inválida: {decision}")
        with self.database.connection() as connection:
            connection.execute(
                """
                INSERT INTO audit_log (
                    actor, action, target_type, target_id,
                    decision, details_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    actor,
                    action,
                    target_type,
                    target_id,
                    decision,
                    _json(dict(details or {})),
                    utc_now(),
                ),
            )

    def recent_audit(self, limit: int = 10) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 100))
        with self.database.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (safe_limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def set_memory(self, scope: str, key: str, value: Any) -> None:
        with self.database.connection() as connection:
            connection.execute(
                """
                INSERT INTO memory_kv (scope, key, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(scope, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (scope, key, _json(value), utc_now()),
            )

    def get_memory(self, scope: str, key: str, default: Any = None) -> Any:
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT value_json FROM memory_kv WHERE scope = ? AND key = ?",
                (scope, key),
            ).fetchone()
        return json.loads(row["value_json"]) if row else default

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        with self.database.connection() as connection:
            prospect_rows = connection.execute(
                "SELECT status, COUNT(*) AS total FROM prospects GROUP BY status"
            ).fetchall()
            pending_tasks = connection.execute(
                "SELECT COUNT(*) AS total FROM agent_tasks WHERE status = 'pending'"
            ).fetchone()["total"]
            messages = connection.execute(
                "SELECT COUNT(*) AS total FROM messages"
            ).fetchone()["total"]
            authorized = connection.execute(
                "SELECT COUNT(*) AS total FROM v_whatsapp_authorized"
            ).fetchone()["total"]
        return {
            "prospects_by_status": {
                row["status"]: row["total"] for row in prospect_rows
            },
            "pending_tasks": pending_tasks,
            "messages": messages,
            "whatsapp_authorized": authorized,
        }

    @staticmethod
    def _row_to_prospect(row: Mapping[str, Any]) -> Prospect:
        return Prospect(
            id=int(row["id"]),
            business_name=row["business_name"],
            contact_name=row["contact_name"],
            phone_e164=row["phone_e164"],
            email=row["email"],
            sector=row["sector"],
            city=row["city"],
            website=row["website"],
            instagram=row["instagram"],
            source=row["source"],
            status=row["status"],
            stage=row["stage"],
            digital_gap=row["digital_gap"],
            notes=row["notes"],
            whatsapp_opt_in=bool(row["whatsapp_opt_in"]),
            consent_source=row["consent_source"],
            do_not_contact=bool(row["do_not_contact"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
