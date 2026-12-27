-- Supabase / Managed PostgreSQL migration blueprint for RFP Response Assistant.
--
-- STATUS: Blueprint ONLY. The current FastAPI runtime connects to SQLite (WAL).
-- Use this schema when porting persistence from backend/app/database.py +
-- backend/app/services/vector_store.py to PostgreSQL + pgvector + Supabase Storage.
-- Never claim production Postgres runtime support until the query layer is ported and tested.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS rfps (
    id BIGSERIAL PRIMARY KEY,
    client_name TEXT NOT NULL,
    value DOUBLE PRECISION,
    date_submitted TEXT,
    deadline TEXT,
    budget_type TEXT DEFAULT 'fixed' CHECK (budget_type IN ('fixed', 'day rate', 'retainer')),
    budget_notes TEXT,
    raw_details TEXT,
    status TEXT DEFAULT 'draft' CHECK (status IN ('draft', 'in_progress', 'submitted', 'won', 'lost')),
    outcome_feedback TEXT,
    source_document TEXT,
    final_doc_link TEXT,
    hubspot_deal_id TEXT,
    salesforce_opportunity_id TEXT,
    bid_owner TEXT DEFAULT '',
    approval_status TEXT DEFAULT 'draft',
    approved_by TEXT DEFAULT '',
    approved_at TIMESTAMPTZ,
    approval_notes TEXT DEFAULT '',
    last_edited_by TEXT DEFAULT '',
    contributors_json TEXT DEFAULT '[]',
    discount_type TEXT DEFAULT 'none',
    discount_value DOUBLE PRECISION DEFAULT 0,
    discount_reason TEXT DEFAULT '',
    discount_internal_note TEXT DEFAULT '',
    vat_mode TEXT DEFAULT 'ex_vat',
    local_only BOOLEAN DEFAULT FALSE,
    exclude_from_learning BOOLEAN DEFAULT FALSE,
    feedback_category TEXT DEFAULT '',
    learning_note TEXT DEFAULT '',
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS services (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT
);

CREATE TABLE IF NOT EXISTS rfp_services (
    rfp_id BIGINT NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    service_id BIGINT NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    PRIMARY KEY (rfp_id, service_id)
);

CREATE TABLE IF NOT EXISTS kb_documents (
    id BIGSERIAL PRIMARY KEY,
    type TEXT NOT NULL CHECK (type IN ('past_proposal', 'boilerplate', 'case_study')),
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    outcome TEXT CHECK (outcome IN ('won', 'lost', 'n/a')) DEFAULT 'n/a',
    source_rfp_id BIGINT REFERENCES rfps(id) ON DELETE SET NULL,
    sector TEXT DEFAULT '',
    client_nameable BOOLEAN DEFAULT TRUE,
    key_metrics TEXT DEFAULT '',
    accreditation_expiry TEXT DEFAULT '',
    exclude_from_learning BOOLEAN DEFAULT FALSE,
    embedding vector(768),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS kb_document_services (
    document_id BIGINT NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
    service_id BIGINT NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    PRIMARY KEY (document_id, service_id)
);

CREATE TABLE IF NOT EXISTS price_items (
    id BIGSERIAL PRIMARY KEY,
    service_id BIGINT REFERENCES services(id) ON DELETE SET NULL,
    description TEXT NOT NULL,
    unit TEXT NOT NULL CHECK (unit IN ('day rate', 'fixed', 'monthly retainer')),
    amount NUMERIC(12, 2) NOT NULL,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS rfp_sections (
    id BIGSERIAL PRIMARY KEY,
    rfp_id BIGINT NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    heading TEXT NOT NULL,
    original_text TEXT NOT NULL,
    classification TEXT CHECK (classification IN ('boilerplate', 'pricing', 'strategic_decision', 'gap', 'compliance_admin')),
    draft_content TEXT,
    final_content TEXT,
    word_limit INTEGER,
    status TEXT DEFAULT 'pending' CHECK (status IN ('pending', 'drafted', 'needs_info', 'resolved', 'approved')),
    provenance_json TEXT,
    sort_order INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS rfp_notes (
    id BIGSERIAL PRIMARY KEY,
    rfp_id BIGINT NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    section_id BIGINT REFERENCES rfp_sections(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS open_questions (
    id BIGSERIAL PRIMARY KEY,
    rfp_id BIGINT NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    section_id BIGINT REFERENCES rfp_sections(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    suggested_default TEXT,
    answer TEXT,
    status TEXT DEFAULT 'open' CHECK (status IN ('open', 'answered'))
);

CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    classification_provider TEXT DEFAULT 'mock',
    classification_model TEXT DEFAULT 'gemini-3.1-flash-lite-preview',
    generation_provider TEXT DEFAULT 'mock',
    generation_model TEXT DEFAULT 'claude-sonnet-4-5',
    system_prompt TEXT,
    tone_of_voice_prompt TEXT,
    gemini_api_key TEXT,
    claude_api_key TEXT,
    groq_api_key TEXT,
    local_base_url TEXT DEFAULT 'http://127.0.0.1:11434/v1',
    local_api_key TEXT,
    mock_google_export BOOLEAN DEFAULT TRUE,
    google_credentials_path TEXT DEFAULT '',
    hubspot_api_key TEXT,
    hubspot_portal_id TEXT,
    extra_config_json TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS users (
    id BIGSERIAL PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT DEFAULT '',
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'editor' CHECK (role IN ('admin', 'brand_lead', 'editor', 'viewer')),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sessions (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGSERIAL PRIMARY KEY,
    actor_email TEXT DEFAULT '',
    actor_role TEXT DEFAULT '',
    auth_mode TEXT DEFAULT 'disabled',
    action TEXT NOT NULL,
    target_type TEXT DEFAULT '',
    target_id TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Append-only immutability trigger (parity with SQLite audit_log triggers)
CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_log_no_update ON audit_log;
CREATE TRIGGER trg_audit_log_no_update
    BEFORE UPDATE ON audit_log FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();

DROP TRIGGER IF EXISTS trg_audit_log_no_delete ON audit_log;
CREATE TRIGGER trg_audit_log_no_delete
    BEFORE DELETE ON audit_log FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();

CREATE TABLE IF NOT EXISTS rfp_comments (
    id BIGSERIAL PRIMARY KEY,
    rfp_id BIGINT NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    section_id BIGINT REFERENCES rfp_sections(id) ON DELETE CASCADE,
    author_email TEXT NOT NULL,
    author_role TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    resolved_by TEXT DEFAULT '',
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS rfp_price_lines (
    id BIGSERIAL PRIMARY KEY,
    rfp_id BIGINT NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    price_item_id BIGINT REFERENCES price_items(id) ON DELETE SET NULL,
    description TEXT NOT NULL,
    unit TEXT NOT NULL CHECK (unit IN ('day rate', 'fixed', 'monthly retainer')),
    master_amount NUMERIC(12, 2) NOT NULL DEFAULT 0,
    override_amount NUMERIC(12, 2),
    cost_rate NUMERIC(12, 2),
    vat_rate TEXT DEFAULT '',
    quantity NUMERIC(10, 2) NOT NULL DEFAULT 1,
    line_discount_pct NUMERIC(5, 2) NOT NULL DEFAULT 0,
    discount_reason TEXT DEFAULT '',
    internal_note TEXT DEFAULT '',
    included BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS rfp_assessments (
    id BIGSERIAL PRIMARY KEY,
    rfp_id BIGINT NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    overall_score INTEGER NOT NULL DEFAULT 0,
    verdict TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL DEFAULT 'mock',
    model TEXT NOT NULL DEFAULT '',
    report_json JSONB NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS rate_limit_events (
    id BIGSERIAL PRIMARY KEY,
    bucket TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rate_limit_bucket_time ON rate_limit_events(bucket, created_at);
CREATE INDEX IF NOT EXISTS idx_rfp_sections_rfp_id ON rfp_sections(rfp_id);
CREATE INDEX IF NOT EXISTS idx_kb_documents_embedding ON kb_documents USING hnsw (embedding vector_cosine_ops);
