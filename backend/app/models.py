"""Database schema DDL, indexes, and default seed data.

Contains:
- All 10 schema tables (rfps, services, rfp_services, kb_documents,
  kb_document_services, price_items, rfp_sections, rfp_notes, open_questions, settings)
- Foreign key constraints with cascading deletes
- Settings singleton constraint CHECK(id = 1)
- Default Master System Prompt & Tone of Voice Prompt
- Pre-populated default services
"""

import os
import sqlite3
from typing import List, Tuple

# ---------------------------------------------------------------------------
# Default Prompts & Seed Data
# ---------------------------------------------------------------------------

# Brand name used in prompts and seed content. Fictional agency for demo purposes.
AGENCY_NAME = "Another Marketing Agency"

# Single source of truth for default model identifiers (also used by services/llm.py).
DEFAULT_CLASSIFICATION_MODEL = "gemini-3.1-flash-lite-preview"
DEFAULT_GENERATION_MODEL = "claude-sonnet-4-5"

DEFAULT_SYSTEM_PROMPT = f"""You are an internal drafting assistant for {AGENCY_NAME}, helping staff prepare first-draft responses to Requests for Proposal (RFPs).

Your task is to generate a first draft for ONE section of an RFP response at a time.
You will be given:
- The original RFP question/requirement text for this section
- Retrieved reference material (past proposals, case studies, testimonials, pitch deck content) relevant to this section
- Structured pricing data, where relevant
- Boilerplate company information, where relevant
- Notes from the account manager (transcript excerpts, bullet points, or specific guidance for this project)

Rules:
1. Only use information present in the material provided. Never invent client names, figures, dates, credentials, past project details, or capabilities that are not explicitly present in your reference material.
2. Pricing figures must be reproduced exactly as given in the structured pricing data. Never estimate, round, or paraphrase a number.
3. If the provided material is insufficient to properly answer the section, write a brief, professional acknowledgement of the requirement (e.g. "We understand the need for..."), then insert the exact marker:
   [MORE INFO REQUIRED: brief description of what's missing]
   Do not attempt to plausibly guess the missing detail.
4. Match the structure, terminology, and level of detail implied by the original RFP question.
5. Write in the voice and style set out in the accompanying tone-of-voice instructions.
6. Output only the drafted section content, plus any [MORE INFO REQUIRED] markers. Do not include commentary about your own process."""

DEFAULT_TONE_PROMPT = f"""Write in {AGENCY_NAME}'s house tone:
- Confident but not arrogant; direct and clear over clever or jargon-heavy
- Human and conversational, avoiding generic "corporate AI" phrasing (e.g. avoid "we are excited to leverage synergies")
- Short, punchy sentences over long compound ones where possible
- Show, don't just claim — back statements with specific evidence from case studies/testimonials rather than vague assertions of quality"""

DEFAULT_SERVICES = [
    "Web Development — Headless CMS",
    "Digital Marketing — PPC",
    "UX/UI Design",
    "SEO — Technical",
    "Content Strategy & Copywriting",
]

# ---------------------------------------------------------------------------
# Schema DDL
# ---------------------------------------------------------------------------

# A KB document archived from a bid that is now under the local-only NDA lock must not feed
# drafting, RAG or tone-of-voice prompts. AND this into every prompt-facing query on kb_documents.
KB_SOURCE_NOT_NDA_LOCKED_SQL = (
    "NOT EXISTS (SELECT 1 FROM rfps nda_rfp WHERE nda_rfp.id = kb_documents.source_rfp_id "
    "AND COALESCE(nda_rfp.local_only, 0) = 1)"
)

SCHEMA_DDL = """
-- 1. Core RFP record
CREATE TABLE IF NOT EXISTS rfps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_name TEXT NOT NULL,
    value NUMERIC,
    date_submitted DATE,
    deadline DATE,
    budget_type TEXT DEFAULT 'fixed',
    budget_notes TEXT,
    raw_details TEXT,
    status TEXT CHECK(status IN ('draft', 'submitted', 'won', 'lost', 'no decision')) DEFAULT 'draft',
    outcome_feedback TEXT,
    source_document TEXT,
    final_doc_link TEXT,
    hubspot_deal_id TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. Editable services list (extensible tag set)
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL
);

-- 3. Junction table for RFP <-> Services (many-to-many)
CREATE TABLE IF NOT EXISTS rfp_services (
    rfp_id INTEGER NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    PRIMARY KEY (rfp_id, service_id)
);

-- 4. Knowledge base documents for RAG
CREATE TABLE IF NOT EXISTS kb_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL CHECK(type IN ('past_proposal', 'case_study', 'testimonial', 'pitch_deck', 'boilerplate')),
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    outcome TEXT CHECK(outcome IN ('won', 'lost', 'n/a') OR outcome IS NULL),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 5. Junction table for KB Document <-> Services (many-to-many tag set)
CREATE TABLE IF NOT EXISTS kb_document_services (
    kb_document_id INTEGER NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
    service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
    PRIMARY KEY (kb_document_id, service_id)
);

-- 6. Structured pricing data
CREATE TABLE IF NOT EXISTS price_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    service_id INTEGER REFERENCES services(id) ON DELETE SET NULL,
    description TEXT NOT NULL,
    unit TEXT NOT NULL CHECK(unit IN ('day rate', 'fixed', 'monthly retainer')),
    amount NUMERIC NOT NULL
);

-- 7. Sections of an individual RFP response
CREATE TABLE IF NOT EXISTS rfp_sections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rfp_id INTEGER NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    heading TEXT NOT NULL,
    original_text TEXT NOT NULL,
    classification TEXT CHECK(classification IN ('boilerplate', 'pricing', 'strategic_decision', 'strategic', 'gap', 'compliance_admin')),
    confidence TEXT CHECK(confidence IN ('high', 'medium', 'low') OR confidence IS NULL),
    clarifying_question TEXT,
    suggested_default TEXT,
    draft_content TEXT,
    draft_engine TEXT DEFAULT '',
    draft_model TEXT DEFAULT '',
    final_content TEXT,
    status TEXT NOT NULL CHECK(status IN ('pending', 'drafted', 'resolved')) DEFAULT 'pending',
    sort_order INTEGER NOT NULL DEFAULT 0
);

-- 8. Account manager notes (hybrid model: whole-RFP or section-level)
CREATE TABLE IF NOT EXISTS rfp_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rfp_id INTEGER NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    section_id INTEGER REFERENCES rfp_sections(id) ON DELETE CASCADE,
    raw_content TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 9. Open questions / gap tracking
CREATE TABLE IF NOT EXISTS open_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rfp_id INTEGER NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    section_id INTEGER REFERENCES rfp_sections(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('open', 'resolved')) DEFAULT 'open',
    resolution TEXT
);

-- 10. App-wide settings (enforced single-row configuration)
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    classification_model TEXT NOT NULL DEFAULT 'gemini-3.1-flash-lite-preview',
    generation_model TEXT NOT NULL DEFAULT 'claude-sonnet-4-5',
    claude_api_key TEXT DEFAULT '',
    gemini_api_key TEXT DEFAULT '',
    mock_google_export INTEGER NOT NULL DEFAULT 1,
    google_credentials_path TEXT DEFAULT 'credentials.json',
    system_prompt TEXT NOT NULL,
    tone_of_voice_prompt TEXT NOT NULL,
    hubspot_api_key TEXT DEFAULT '',
    hubspot_portal_id TEXT DEFAULT ''
);

-- 11. Users for local auth and mapped SSO principals
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL,
    full_name TEXT DEFAULT '',
    password_hash TEXT DEFAULT '',
    role TEXT NOT NULL CHECK(role IN ('admin', 'brand_lead', 'editor', 'viewer')) DEFAULT 'editor',
    provider TEXT NOT NULL DEFAULT 'local',
    external_sub TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 12. Server-side opaque sessions for local auth (stored hashed)
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 12b. Browsers each local user has signed in from (stored hashed). They grant no access; they only keep
-- other people's wrong passwords from blocking that user's sign-in.
CREATE TABLE IF NOT EXISTS known_devices (
    token_hash TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL,
    PRIMARY KEY (token_hash, user_id)
);

-- 12c. One-time links for choosing a new password (stored hashed), at most one per user
CREATE TABLE IF NOT EXISTS password_resets (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL
);

-- 13. Append-only security & operational audit log
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_email TEXT NOT NULL DEFAULT 'system',
    actor_role TEXT NOT NULL DEFAULT 'admin',
    action TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT '',
    target_id TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 14. Reviewer comments / feedback (read-only viewers CAN create & resolve review comments)
CREATE TABLE IF NOT EXISTS rfp_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rfp_id INTEGER NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    section_id INTEGER REFERENCES rfp_sections(id) ON DELETE CASCADE,
    author_email TEXT NOT NULL DEFAULT 'reviewer',
    author_role TEXT NOT NULL DEFAULT 'viewer',
    body TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('open', 'resolved')) DEFAULT 'open',
    resolved_by TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 15. Case-by-case RFP pricing lines (overrides master price_items without mutating them)
CREATE TABLE IF NOT EXISTS rfp_price_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rfp_id INTEGER NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    price_item_id INTEGER REFERENCES price_items(id) ON DELETE SET NULL,
    description TEXT NOT NULL,
    unit TEXT NOT NULL CHECK(unit IN ('day rate', 'fixed', 'monthly retainer')),
    master_amount REAL NOT NULL DEFAULT 0,
    override_amount REAL,
    quantity REAL NOT NULL DEFAULT 1,
    line_discount_pct REAL NOT NULL DEFAULT 0,
    discount_reason TEXT DEFAULT '',
    internal_note TEXT DEFAULT '',
    included INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0
);

-- 16. Persisted AI Brief Compliance Assessments (Red Team Reviews)
CREATE TABLE IF NOT EXISTS rfp_assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rfp_id INTEGER NOT NULL REFERENCES rfps(id) ON DELETE CASCADE,
    overall_score INTEGER NOT NULL DEFAULT 0,
    verdict TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL DEFAULT 'mock',
    model TEXT NOT NULL DEFAULT '',
    report_json TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 17. Shared rate-limit event buckets (works across multiple workers & restarts)
CREATE TABLE IF NOT EXISTS rate_limit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bucket TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rate_limit_bucket_time ON rate_limit_events(bucket, created_at);

-- Performance & Foreign Key Indexes
CREATE INDEX IF NOT EXISTS idx_rfp_sections_rfp_id ON rfp_sections(rfp_id);
CREATE INDEX IF NOT EXISTS idx_rfp_notes_rfp_id ON rfp_notes(rfp_id);
CREATE INDEX IF NOT EXISTS idx_rfp_notes_section_id ON rfp_notes(section_id);
CREATE INDEX IF NOT EXISTS idx_open_questions_rfp_id ON open_questions(rfp_id);
CREATE INDEX IF NOT EXISTS idx_open_questions_section_id ON open_questions(section_id);
CREATE INDEX IF NOT EXISTS idx_price_items_service_id ON price_items(service_id);
CREATE INDEX IF NOT EXISTS idx_kb_documents_type ON kb_documents(type);
CREATE INDEX IF NOT EXISTS idx_kb_documents_outcome ON kb_documents(outcome);
"""


def create_tables(conn: sqlite3.Connection) -> None:
    """Execute SQLite schema table and index creation with safe column migrations."""
    conn.executescript(SCHEMA_DDL)

    # Idempotent column migrations for existing SQLite databases
    migrations = [
        ("deadline", "ALTER TABLE rfps ADD COLUMN deadline DATE;"),
        ("budget_type", "ALTER TABLE rfps ADD COLUMN budget_type TEXT DEFAULT 'fixed';"),
        ("budget_notes", "ALTER TABLE rfps ADD COLUMN budget_notes TEXT;"),
        ("raw_details", "ALTER TABLE rfps ADD COLUMN raw_details TEXT;"),
        ("approval_status", "ALTER TABLE rfps ADD COLUMN approval_status TEXT DEFAULT 'draft';"),
        ("approved_by", "ALTER TABLE rfps ADD COLUMN approved_by TEXT DEFAULT '';"),
        ("approved_at", "ALTER TABLE rfps ADD COLUMN approved_at TEXT DEFAULT '';"),
        ("approval_notes", "ALTER TABLE rfps ADD COLUMN approval_notes TEXT DEFAULT '';"),
        ("discount_type", "ALTER TABLE rfps ADD COLUMN discount_type TEXT DEFAULT 'none';"),
        ("discount_value", "ALTER TABLE rfps ADD COLUMN discount_value REAL DEFAULT 0;"),
        ("discount_reason", "ALTER TABLE rfps ADD COLUMN discount_reason TEXT DEFAULT '';"),
        ("discount_internal_note", "ALTER TABLE rfps ADD COLUMN discount_internal_note TEXT DEFAULT '';"),
        ("vat_mode", "ALTER TABLE rfps ADD COLUMN vat_mode TEXT DEFAULT 'ex_vat';"),
        ("local_only", "ALTER TABLE rfps ADD COLUMN local_only INTEGER DEFAULT 0;"),
        ("exclude_from_learning", "ALTER TABLE rfps ADD COLUMN exclude_from_learning INTEGER DEFAULT 0;"),
        ("feedback_category", "ALTER TABLE rfps ADD COLUMN feedback_category TEXT DEFAULT '';"),
        ("learning_note", "ALTER TABLE rfps ADD COLUMN learning_note TEXT DEFAULT '';"),
        ("bid_owner", "ALTER TABLE rfps ADD COLUMN bid_owner TEXT DEFAULT '';"),
        ("last_edited_by", "ALTER TABLE rfps ADD COLUMN last_edited_by TEXT DEFAULT '';"),
        ("contributors_json", "ALTER TABLE rfps ADD COLUMN contributors_json TEXT DEFAULT '[]';"),
        ("salesforce_opportunity_id", "ALTER TABLE rfps ADD COLUMN salesforce_opportunity_id TEXT DEFAULT '';"),
    ]
    cur = conn.execute("PRAGMA table_info(rfps);")
    existing_cols = {row["name"] if hasattr(row, "keys") else row[1] for row in cur.fetchall()}
    for col_name, alter_stmt in migrations:
        if col_name not in existing_cols:
            try:
                conn.execute(alter_stmt)
            except sqlite3.OperationalError:
                pass

    settings_migrations = [
        ("weight_won", "ALTER TABLE settings ADD COLUMN weight_won REAL DEFAULT 1.25;"),
        ("weight_lost", "ALTER TABLE settings ADD COLUMN weight_lost REAL DEFAULT 0.90;"),
        ("hubspot_api_key", "ALTER TABLE settings ADD COLUMN hubspot_api_key TEXT DEFAULT '';"),
        ("hubspot_portal_id", "ALTER TABLE settings ADD COLUMN hubspot_portal_id TEXT DEFAULT '';"),
        ("classification_provider", "ALTER TABLE settings ADD COLUMN classification_provider TEXT DEFAULT 'auto';"),
        ("generation_provider", "ALTER TABLE settings ADD COLUMN generation_provider TEXT DEFAULT 'auto';"),
        ("groq_api_key", "ALTER TABLE settings ADD COLUMN groq_api_key TEXT DEFAULT '';"),
        ("local_base_url", "ALTER TABLE settings ADD COLUMN local_base_url TEXT DEFAULT 'http://127.0.0.1:11434/v1';"),
        ("local_api_key", "ALTER TABLE settings ADD COLUMN local_api_key TEXT DEFAULT '';"),
        ("agency_name", "ALTER TABLE settings ADD COLUMN agency_name TEXT DEFAULT 'Another Marketing Agency';"),
        ("product_tagline", "ALTER TABLE settings ADD COLUMN product_tagline TEXT DEFAULT 'RFP Response Assistant';"),
        ("logo_light", "ALTER TABLE settings ADD COLUMN logo_light TEXT DEFAULT '';"),
        ("logo_dark", "ALTER TABLE settings ADD COLUMN logo_dark TEXT DEFAULT '';"),
        ("accent_color", "ALTER TABLE settings ADD COLUMN accent_color TEXT DEFAULT '';"),
        ("accent_dark_color", "ALTER TABLE settings ADD COLUMN accent_dark_color TEXT DEFAULT '';"),
        ("danger_color", "ALTER TABLE settings ADD COLUMN danger_color TEXT DEFAULT '';"),
        ("warning_color", "ALTER TABLE settings ADD COLUMN warning_color TEXT DEFAULT '';"),
        ("success_color", "ALTER TABLE settings ADD COLUMN success_color TEXT DEFAULT '';"),
        ("setup_completed", "ALTER TABLE settings ADD COLUMN setup_completed INTEGER DEFAULT 0;"),
        ("trial_mode", "ALTER TABLE settings ADD COLUMN trial_mode INTEGER DEFAULT 1;"),
        ("surface_tone", "ALTER TABLE settings ADD COLUMN surface_tone TEXT DEFAULT 'stone';"),
        ("font_preset", "ALTER TABLE settings ADD COLUMN font_preset TEXT DEFAULT 'sans';"),
        ("radius_preset", "ALTER TABLE settings ADD COLUMN radius_preset TEXT DEFAULT 'balanced';"),
        ("doc_page_size", "ALTER TABLE settings ADD COLUMN doc_page_size TEXT DEFAULT 'a4';"),
        ("doc_different_first_page", "ALTER TABLE settings ADD COLUMN doc_different_first_page INTEGER DEFAULT 1;"),
        ("doc_cover_show_legal_footer", "ALTER TABLE settings ADD COLUMN doc_cover_show_legal_footer INTEGER DEFAULT 1;"),
        ("doc_show_cover_accent_bar", "ALTER TABLE settings ADD COLUMN doc_show_cover_accent_bar INTEGER DEFAULT 1;"),
        ("doc_cover_subtitle", "ALTER TABLE settings ADD COLUMN doc_cover_subtitle TEXT DEFAULT 'Proposal Response';"),
        ("doc_show_toc", "ALTER TABLE settings ADD COLUMN doc_show_toc INTEGER DEFAULT 1;"),
        ("doc_show_page_numbers", "ALTER TABLE settings ADD COLUMN doc_show_page_numbers INTEGER DEFAULT 1;"),
        ("doc_header_text", "ALTER TABLE settings ADD COLUMN doc_header_text TEXT DEFAULT '';"),
        ("doc_header_show_client", "ALTER TABLE settings ADD COLUMN doc_header_show_client INTEGER DEFAULT 1;"),
        ("doc_header_logo", "ALTER TABLE settings ADD COLUMN doc_header_logo TEXT DEFAULT '';"),
        ("doc_header_image_position", "ALTER TABLE settings ADD COLUMN doc_header_image_position TEXT DEFAULT 'left';"),
        ("doc_footer_text", "ALTER TABLE settings ADD COLUMN doc_footer_text TEXT DEFAULT 'Confidential — prepared for {{client_name}}';"),
        ("doc_footer_image", "ALTER TABLE settings ADD COLUMN doc_footer_image TEXT DEFAULT '';"),
        ("doc_footer_image_position", "ALTER TABLE settings ADD COLUMN doc_footer_image_position TEXT DEFAULT 'none';"),
        ("doc_company_legal_name", "ALTER TABLE settings ADD COLUMN doc_company_legal_name TEXT DEFAULT '';"),
        ("doc_company_jurisdiction", "ALTER TABLE settings ADD COLUMN doc_company_jurisdiction TEXT DEFAULT '';"),
        ("doc_company_reg_number", "ALTER TABLE settings ADD COLUMN doc_company_reg_number TEXT DEFAULT '';"),
        ("doc_vat_number", "ALTER TABLE settings ADD COLUMN doc_vat_number TEXT DEFAULT '';"),
        ("doc_registered_address", "ALTER TABLE settings ADD COLUMN doc_registered_address TEXT DEFAULT '';"),
        ("doc_contact_line", "ALTER TABLE settings ADD COLUMN doc_contact_line TEXT DEFAULT '';"),
        ("doc_cover_show_tagline", "ALTER TABLE settings ADD COLUMN doc_cover_show_tagline INTEGER DEFAULT 0;"),
        ("tov_learn_from_won", "ALTER TABLE settings ADD COLUMN tov_learn_from_won INTEGER DEFAULT 1;"),
        ("tov_banned_phrases", "ALTER TABLE settings ADD COLUMN tov_banned_phrases TEXT DEFAULT '';"),
        ("tov_uk_english", "ALTER TABLE settings ADD COLUMN tov_uk_english INTEGER DEFAULT 1;"),
        ("require_approval_for_export", "ALTER TABLE settings ADD COLUMN require_approval_for_export INTEGER DEFAULT 0;"),
        ("editors_see_margin", "ALTER TABLE settings ADD COLUMN editors_see_margin INTEGER DEFAULT 1;"),
    ]
    cur_kb = conn.execute("PRAGMA table_info(kb_documents);")
    existing_kb_cols = {row["name"] if hasattr(row, "keys") else row[1] for row in cur_kb.fetchall()}
    for col_name, alter_stmt in [
        ("exclude_from_learning", "ALTER TABLE kb_documents ADD COLUMN exclude_from_learning INTEGER DEFAULT 0;"),
        ("sector", "ALTER TABLE kb_documents ADD COLUMN sector TEXT DEFAULT '';"),
        ("client_nameable", "ALTER TABLE kb_documents ADD COLUMN client_nameable INTEGER DEFAULT 1;"),
        ("key_metrics", "ALTER TABLE kb_documents ADD COLUMN key_metrics TEXT DEFAULT '';"),
        ("accreditation_expiry", "ALTER TABLE kb_documents ADD COLUMN accreditation_expiry TEXT DEFAULT '';"),
        ("source_rfp_id", "ALTER TABLE kb_documents ADD COLUMN source_rfp_id INTEGER;"),
    ]:
        if col_name not in existing_kb_cols:
            try:
                conn.execute(alter_stmt)
            except sqlite3.OperationalError:
                pass

    cur_pl = conn.execute("PRAGMA table_info(rfp_price_lines);")
    existing_pl_cols = {row["name"] if hasattr(row, "keys") else row[1] for row in cur_pl.fetchall()}
    if "cost_rate" not in existing_pl_cols:
        try:
            conn.execute("ALTER TABLE rfp_price_lines ADD COLUMN cost_rate REAL;")
        except sqlite3.OperationalError:
            pass
    if "vat_rate" not in existing_pl_cols:
        try:
            conn.execute("ALTER TABLE rfp_price_lines ADD COLUMN vat_rate TEXT DEFAULT '';")
        except sqlite3.OperationalError:
            pass
    cur_sec = conn.execute("PRAGMA table_info(rfp_sections);")
    existing_sec_cols = {row["name"] if hasattr(row, "keys") else row[1] for row in cur_sec.fetchall()}
    if "word_limit" not in existing_sec_cols:
        try:
            conn.execute("ALTER TABLE rfp_sections ADD COLUMN word_limit INTEGER;")
        except sqlite3.OperationalError:
            pass
    # Which engine wrote the draft, so sample text is still labelled after the page is reloaded
    for col_name in ("draft_engine", "draft_model"):
        if col_name not in existing_sec_cols:
            try:
                conn.execute(f"ALTER TABLE rfp_sections ADD COLUMN {col_name} TEXT DEFAULT '';")
            except sqlite3.OperationalError:
                pass
    cur_s = conn.execute("PRAGMA table_info(settings);")
    existing_s_cols = {row["name"] if hasattr(row, "keys") else row[1] for row in cur_s.fetchall()}
    for col_name, alter_stmt in settings_migrations:
        if col_name not in existing_s_cols:
            try:
                conn.execute(alter_stmt)
            except sqlite3.OperationalError:
                pass

    # Make audit_log append-only via SQLite triggers
    conn.executescript("""
        CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_update
        BEFORE UPDATE ON audit_log
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only');
        END;
        CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_delete
        BEFORE DELETE ON audit_log
        BEGIN
            SELECT RAISE(ABORT, 'audit_log is append-only');
        END;
    """)

    # Upgrade legacy users CHECK constraint to include 'brand_lead' if needed
    u_sql_row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users';").fetchone()
    u_sql = (u_sql_row[0] if u_sql_row else "") or ""
    if u_sql and "brand_lead" not in u_sql:
        try:
            conn.execute("PRAGMA foreign_keys = OFF;")
            conn.executescript("""
                CREATE TABLE users_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL,
                    full_name TEXT DEFAULT '',
                    password_hash TEXT DEFAULT '',
                    role TEXT NOT NULL CHECK(role IN ('admin', 'brand_lead', 'editor', 'viewer')) DEFAULT 'editor',
                    provider TEXT NOT NULL DEFAULT 'local',
                    external_sub TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                INSERT INTO users_new (id, email, full_name, password_hash, role, provider, external_sub, created_at)
                SELECT id, email, full_name, password_hash, role, provider, external_sub, created_at FROM users;
                DROP TABLE users;
                ALTER TABLE users_new RENAME TO users;
            """)
        finally:
            conn.execute("PRAGMA foreign_keys = ON;")



SEED_PRICE_ITEMS = [
    (1, 1, "Senior Full-Stack Engineer", "day rate", 850.0),
    (2, 3, "Principal UX/UI Designer", "day rate", 900.0),
    (3, 4, "Comprehensive Technical SEO & Accessibility Audit", "fixed", 3500.0),
    (4, 2, "Monthly Multi-Channel PPC Management", "monthly retainer", 2200.0),
    (5, 1, "Core Headless CMS Web Application Package", "fixed", 16500.0),
    (6, 1, "Enterprise SLA Support & Maintenance Retainer", "monthly retainer", 5000.0),
    (7, 5, "Digital Discovery Sprint & Content Architecture", "fixed", 6000.0),
    (8, 1, "Senior QA & Assistive Technology Test Specialist", "day rate", 750.0),
]

# All organisations, people and identifiers below are fictional.
SEED_KB_DOCUMENTS = [
    {
        "id": 1,
        "type": "past_proposal",
        "title": "Enterprise Web Platform & Multi-Channel Digital Marketing for Retail Group",
        "content": (
            "Delivered an enterprise-grade headless CMS web platform and integrated PPC digital marketing "
            "campaign for a national UK retail brand. Architecture used a headless CMS with a statically "
            "rendered front end, microservices integration, technical SEO foundations, and sub-second page loads. "
            "Achieved 40% organic traffic growth and £85k contract value. Outcome: Won proposal."
        ),
        "outcome": "won",
        "service_ids": [1, 2, 3],
    },
    {
        "id": 2,
        "type": "past_proposal",
        "title": "Web Development & Digital Marketing Portal for Regional Travel Association",
        "content": (
            "Proposed a generic monolithic CMS web portal and digital marketing campaign for regional tourism bookings "
            "with standard booking engine integration, basic PPC management, and a shared relational database. "
            "Total contract value £45k. Outcome: Lost proposal."
        ),
        "outcome": "lost",
        "service_ids": [1, 2],
    },
    {
        "id": 3,
        "type": "case_study",
        "title": "Northwind Renewables Digital Replatforming & Performance Optimisation",
        "content": (
            f"{AGENCY_NAME} re-architected Northwind Renewables' digital platform from legacy infrastructure to a "
            "high-speed headless CMS. Verified post-launch results: +45% organic conversion rate, 3.2s faster core "
            "page loads (average LCP from 4.1s to 0.9s), +140% mobile engagement, and 99.99% uptime during peak "
            "winter traffic. Infrastructure deployed on carbon-neutral UK cloud hosting."
        ),
        "outcome": "n/a",
        "service_ids": [1, 3, 4],
    },
    {
        "id": 4,
        "type": "boilerplate",
        "title": f"{AGENCY_NAME} Corporate Overview & Credentials",
        "content": (
            f"{AGENCY_NAME} is a UK digital agency specialising in high-performance web development, digital "
            "marketing, and user experience design. Founded in 2016, our multidisciplinary team of 28 specialists "
            "has delivered over 120 digital solutions across public and private sectors. We maintain ISO 27001 "
            "certified information security management, Cyber Essentials Plus accreditation, and £5,000,000 "
            "professional indemnity insurance (with £10,000,000 public liability insurance). Company registration "
            "number: 00000000; VAT number: GB 000 0000 00. Registered office: 1 Example Street, Exampletown, EX1 1AA, UK."
        ),
        "outcome": "n/a",
        "service_ids": [1, 2, 3, 4, 5],
    },
    {
        "id": 5,
        "type": "testimonial",
        "title": "Northwind Renewables CTO Commendation",
        "content": (
            f"{AGENCY_NAME} delivered our digital transformation ahead of schedule and with flawless code quality. "
            "Their command of headless architecture solved our performance bottlenecks in record time, while their "
            "transparent pricing and proactive project management made them an invaluable partner throughout our "
            "replatforming. — Alex Example, Chief Technology Officer, Northwind Renewables (fictional)"
        ),
        "outcome": "n/a",
        "service_ids": [1, 3],
    },
]


def seed_sample_prices(conn: sqlite3.Connection) -> None:
    """Insert the sample rate card, skipping ids already in use and services that were deleted."""
    for item in SEED_PRICE_ITEMS:
        conn.execute(
            """
            INSERT OR IGNORE INTO price_items (id, service_id, description, unit, amount)
            SELECT ?, id, ?, ?, ? FROM services WHERE id = ?;
            """,
            (item[0], *item[2:], item[1]),
        )


def seed_sample_documents(conn: sqlite3.Connection) -> None:
    """Insert the sample knowledge base documents, skipping ids already in use."""
    for doc in SEED_KB_DOCUMENTS:
        added = conn.execute(
            "INSERT OR IGNORE INTO kb_documents (id, type, title, content, outcome) VALUES (?, ?, ?, ?, ?);",
            (doc["id"], doc["type"], doc["title"], doc["content"], doc["outcome"]),
        ).rowcount
        for sid in doc.get("service_ids", []) if added else []:
            conn.execute(
                "INSERT OR IGNORE INTO kb_document_services (kb_document_id, service_id) SELECT ?, id FROM services WHERE id = ?;",
                (doc["id"], sid),
            )


def remove_sample_data(conn: sqlite3.Connection) -> Tuple[int, List[int]]:
    """Delete samples nobody has edited. Returns how many prices went, and the ids of the documents."""
    prices = sum(
        conn.execute(
            "DELETE FROM price_items WHERE id = ? AND description = ? AND unit = ? AND amount = ?;", (item[0], *item[2:])
        ).rowcount
        for item in SEED_PRICE_ITEMS
    )
    documents = [
        doc["id"]
        for doc in SEED_KB_DOCUMENTS
        if conn.execute(
            "DELETE FROM kb_documents WHERE id = ? AND title = ? AND content = ?;", (doc["id"], doc["title"], doc["content"])
        ).rowcount
    ]
    return prices, documents


def seed_defaults(conn: sqlite3.Connection) -> None:
    """On the first start, insert the settings row, default services and (outside production) sample data."""
    first_run = not conn.execute("SELECT 1 FROM settings WHERE id = 1;").fetchone()
    # Seed settings singleton if not already existing
    conn.execute(
        """
        INSERT OR IGNORE INTO settings (
            id, classification_model, generation_model, claude_api_key, gemini_api_key,
            mock_google_export, google_credentials_path, system_prompt, tone_of_voice_prompt
        ) VALUES (1, ?, ?, '', '', 1, 'credentials.json', ?, ?);
        """,
        (DEFAULT_CLASSIFICATION_MODEL, DEFAULT_GENERATION_MODEL, DEFAULT_SYSTEM_PROMPT, DEFAULT_TONE_PROMPT)
    )

    if not first_run:
        return  # anything missing now was deleted on purpose

    for service_name in DEFAULT_SERVICES:
        conn.execute("INSERT OR IGNORE INTO services (name) VALUES (?);", (service_name,))

    # Invented prices and case studies must not find their way into a real company's bids.
    is_production = os.environ.get("APP_ENV", os.environ.get("ENV", "")).strip().lower() == "production"
    choice = os.environ.get("LOAD_SAMPLE_DATA", "").strip()
    if choice == "0" or (is_production and choice != "1"):
        conn.execute("UPDATE settings SET trial_mode = 0 WHERE id = 1;")
        return
    seed_sample_prices(conn)
    seed_sample_documents(conn)

