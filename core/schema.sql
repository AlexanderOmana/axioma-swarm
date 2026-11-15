-- Esquema SQLite de Axioma Swarm (Fase 1).
--
-- Invariantes de seguridad:
-- - HERMES solo puede escribir a un teléfono que aparezca en
--   v_whatsapp_authorized: status='prospect', opt-in explícito y sin DNC.
-- - Los contactos personales no se almacenan en prospects. Aunque alguien los
--   insertara, status='personal' nunca aparece en la vista autorizada.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

INSERT OR IGNORE INTO schema_migrations (version) VALUES (1);

CREATE TABLE IF NOT EXISTS owner_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    full_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    website TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    skills_json TEXT NOT NULL DEFAULT '[]',
    services_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prospects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_name TEXT NOT NULL,
    contact_name TEXT,
    phone_e164 TEXT NOT NULL UNIQUE,
    email TEXT,
    sector TEXT,
    city TEXT,
    website TEXT,
    instagram TEXT,
    source TEXT NOT NULL DEFAULT 'manual',
    status TEXT NOT NULL DEFAULT 'prospect'
        CHECK (status IN ('prospect', 'customer', 'personal', 'discarded')),
    stage TEXT NOT NULL DEFAULT 'new'
        CHECK (stage IN (
            'new', 'researched', 'contacted', 'interested',
            'proposal', 'negotiation', 'won', 'lost'
        )),
    digital_gap TEXT,
    notes TEXT,
    whatsapp_opt_in INTEGER NOT NULL DEFAULT 0
        CHECK (whatsapp_opt_in IN (0, 1)),
    consent_source TEXT,
    do_not_contact INTEGER NOT NULL DEFAULT 0
        CHECK (do_not_contact IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_prospects_status ON prospects (status);
CREATE INDEX IF NOT EXISTS idx_prospects_stage ON prospects (stage);
CREATE INDEX IF NOT EXISTS idx_prospects_updated ON prospects (updated_at);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prospect_id INTEGER REFERENCES prospects (id) ON DELETE RESTRICT,
    channel TEXT NOT NULL CHECK (channel IN ('telegram', 'whatsapp', 'cli', 'system')),
    direction TEXT NOT NULL CHECK (direction IN ('inbound', 'outbound', 'internal')),
    body TEXT NOT NULL,
    external_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_channel_created
    ON messages (channel, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_prospect
    ON messages (prospect_id, created_at);

CREATE TABLE IF NOT EXISTS agent_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent TEXT NOT NULL
        CHECK (agent IN ('nexus', 'argo', 'lumin', 'themis', 'lumiere', 'hermes')),
    task_type TEXT NOT NULL,
    prospect_id INTEGER REFERENCES prospects (id) ON DELETE SET NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'done', 'failed', 'blocked')),
    result_json TEXT,
    error TEXT,
    parent_id INTEGER REFERENCES agent_tasks (id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_agent_status
    ON agent_tasks (agent, status, created_at);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    decision TEXT NOT NULL CHECK (decision IN ('allowed', 'denied', 'info')),
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log (action, decision);

CREATE TABLE IF NOT EXISTS memory_kv (
    scope TEXT NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (scope, key)
);


-- Leads crudos de ARGO: negocios encontrados sin teléfono/contacto
-- validable. No son prospectos (prospects exige phone_e164 único);
-- se conservan para enriquecer después (IG, web, Google Places).
CREATE TABLE IF NOT EXISTS raw_leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    sector TEXT,
    city TEXT,
    zone TEXT,
    lat REAL,
    lon REAL,
    phone_raw TEXT,
    website TEXT,
    instagram TEXT,
    source TEXT NOT NULL DEFAULT 'argo',
    source_ref TEXT,
    found_at TEXT NOT NULL,
    UNIQUE (name, lat, lon)
);

CREATE INDEX IF NOT EXISTS idx_raw_leads_sector ON raw_leads (sector, city);

-- Auditorías de LUMIN: revisión pasiva de la web de cada prospecto.
CREATE TABLE IF NOT EXISTS site_audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prospect_id INTEGER NOT NULL REFERENCES prospects(id),
    url TEXT NOT NULL,
    http_status INTEGER,
    final_url TEXT,
    ssl_ok INTEGER,
    ssl_days_left INTEGER,
    response_ms INTEGER,
    mobile_ok INTEGER,
    security_score INTEGER,
    relevance_score INTEGER,
    hijacked INTEGER,
    findings_json TEXT NOT NULL DEFAULT '{}',
    ai_summary TEXT,
    score INTEGER,
    audited_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_site_audits_prospect ON site_audits (prospect_id, audited_at DESC);

-- Única puerta de salida de WhatsApp. No consultar prospects directamente
-- para enviar: usar siempre esta vista y auditarla.
CREATE VIEW IF NOT EXISTS v_whatsapp_authorized AS
SELECT
    id,
    business_name,
    contact_name,
    phone_e164
FROM prospects
WHERE status = 'prospect'
  AND whatsapp_opt_in = 1
  AND do_not_contact = 0;

-- Documentos de THEMIS: propuestas, contratos y NDAs generados.
-- NUNCA se envían solos: todo documento nace en pending_review y
-- requiere aprobación humana explícita antes de cualquier salida.
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_type TEXT NOT NULL,              -- propuesta|contrato|nda|cotizacion|otro
    title TEXT NOT NULL,
    prospect_id INTEGER REFERENCES prospects(id),
    body_md TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_review', -- pending_review|approved|rejected|sent
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_documents_status ON documents (status, created_at DESC);

-- Contenido de LUMIERE: borradores de posts, captions, pitches.
-- Todo nace en pending_review — nada se publica sin aprobación.
CREATE TABLE IF NOT EXISTS content_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,                  -- post|caption|pitch|bio|guion
    topic TEXT,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_review', -- pending_review|approved|rejected|published
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_content_status ON content_items (status, created_at DESC);

-- Borradores de outreach de HERMES. HERMES jamás envía: solo redacta
-- mensajes para prospectos que pasan WhatsAppGuard.authorize().
-- El humano aprueba y envía manualmente (por ahora).
CREATE TABLE IF NOT EXISTS outreach_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prospect_id INTEGER NOT NULL REFERENCES prospects(id),
    channel TEXT NOT NULL DEFAULT 'whatsapp', -- whatsapp|instagram|email
    body TEXT NOT NULL,
    guard_decision TEXT NOT NULL,        -- allowed|denied:<reason>
    status TEXT NOT NULL DEFAULT 'pending_approval', -- pending_approval|approved|rejected|sent
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_outreach_status ON outreach_drafts (status, created_at DESC);
