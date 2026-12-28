"""API router for application settings management.

Secrets policy: API keys are write-only from the browser's point of view. GET returns a
masked value (`••••` + last four characters) and PUT ignores any value that still
carries the mask so an unchanged form never overwrites a stored key with its mask.
"""

import sqlite3
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, status

from app.database import get_db
from app.models import remove_sample_data
from app.schemas import (
    MAX_MONEY,
    ConfigBundleApplyRequest,
    ConfigBundleResponse,
    ProviderModelsRequest,
    ProviderModelsResponse,
    SettingsResponse,
    SettingsUpdate,
)
from app.services.auth import Principal, enforce_ai_rate_limit, enforce_endpoint_rate_limit, get_current_principal, record_audit_event, require_roles
from app.services.crypto import encrypt_secret
from app.services.llm import DEFAULT_LOCAL_BASE_URL, list_provider_models, validate_outbound_url
from app.services.vector_store import get_vector_store

router = APIRouter(prefix="/settings", tags=["Settings"])

SECRET_FIELDS = ("claude_api_key", "gemini_api_key", "groq_api_key", "local_api_key", "hubspot_api_key")
MASK = "••••"


def mask_secret(value: str) -> str:
    """Return a masked representation that reveals only the last four characters."""
    value = (value or "").strip()
    if not value:
        return ""
    return f"{MASK}{value[-4:]}" if len(value) > 4 else MASK


def is_masked(value: str) -> bool:
    return isinstance(value, str) and value.startswith(MASK)


def _row_to_settings_dict(row: sqlite3.Row) -> dict:
    """Convert SQLite row to dictionary with correct types for SettingsResponse."""
    import os
    from app.services.crypto import decrypt_secret
    data = dict(row)
    data["mock_google_export"] = bool(data.get("mock_google_export", 1))

    env_map = {
        "claude_api_key": ("CLAUDE_API_KEY", "ANTHROPIC_API_KEY"),
        "gemini_api_key": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "groq_api_key": ("GROQ_API_KEY",),
        "local_base_url": ("LOCAL_BASE_URL",),
        "local_api_key": ("LOCAL_API_KEY",),
        "hubspot_api_key": ("HUBSPOT_API_KEY",),
        "hubspot_portal_id": ("HUBSPOT_PORTAL_ID",),
    }
    managed_by_env = []
    for field, env_names in env_map.items():
        if any(os.environ.get(n, "").strip() for n in env_names):
            managed_by_env.append(field)

    for field in SECRET_FIELDS:
        if field in managed_by_env:
            data[field] = "••••env"
            continue
        try:
            decrypted = decrypt_secret(data.get(field) or "")
        except RuntimeError:
            decrypted = "saved"
        data[field] = mask_secret(decrypted)

    data["managed_by_env"] = managed_by_env
    data["google_credentials_path"] = data.get("google_credentials_path") or "credentials.json"
    data["weight_won"] = float(data.get("weight_won") if data.get("weight_won") is not None else 1.25)
    data["weight_lost"] = float(data.get("weight_lost") if data.get("weight_lost") is not None else 0.90)
    data["hubspot_portal_id"] = data.get("hubspot_portal_id") or ""
    data["classification_provider"] = data.get("classification_provider") or "auto"
    data["generation_provider"] = data.get("generation_provider") or "auto"
    data["local_base_url"] = data.get("local_base_url") or DEFAULT_LOCAL_BASE_URL
    data["agency_name"] = data.get("agency_name") or "Another Marketing Agency"
    data["product_tagline"] = data.get("product_tagline") or "RFP Response Assistant"
    data["logo_light"] = data.get("logo_light") or ""
    data["logo_dark"] = data.get("logo_dark") or ""
    data["accent_color"] = data.get("accent_color") or ""
    data["accent_dark_color"] = data.get("accent_dark_color") or ""
    data["danger_color"] = data.get("danger_color") or ""
    data["warning_color"] = data.get("warning_color") or ""
    data["success_color"] = data.get("success_color") or ""
    data["setup_completed"] = bool(data.get("setup_completed", 0))
    data["trial_mode"] = bool(data.get("trial_mode", 1))
    data["surface_tone"] = data.get("surface_tone") or "stone"
    data["font_preset"] = data.get("font_preset") or "sans"
    data["radius_preset"] = data.get("radius_preset") or "balanced"
    data["doc_page_size"] = data.get("doc_page_size") or "a4"
    data["doc_different_first_page"] = bool(1 if data.get("doc_different_first_page") is None else data.get("doc_different_first_page"))
    data["doc_cover_show_legal_footer"] = bool(1 if data.get("doc_cover_show_legal_footer") is None else data.get("doc_cover_show_legal_footer"))
    data["doc_show_cover_accent_bar"] = bool(1 if data.get("doc_show_cover_accent_bar") is None else data.get("doc_show_cover_accent_bar"))
    data["doc_cover_show_tagline"] = bool(0 if data.get("doc_cover_show_tagline") is None else data.get("doc_cover_show_tagline"))
    data["doc_cover_subtitle"] = data.get("doc_cover_subtitle") or "Proposal Response"
    data["doc_show_toc"] = bool(1 if data.get("doc_show_toc") is None else data.get("doc_show_toc"))
    data["doc_show_page_numbers"] = bool(1 if data.get("doc_show_page_numbers") is None else data.get("doc_show_page_numbers"))
    data["doc_header_text"] = data.get("doc_header_text") or ""
    data["doc_header_show_client"] = bool(1 if data.get("doc_header_show_client") is None else data.get("doc_header_show_client"))
    data["doc_header_logo"] = data.get("doc_header_logo") or ""
    data["doc_header_image_position"] = data.get("doc_header_image_position") or "left"
    data["doc_footer_text"] = (
        data.get("doc_footer_text")
        if data.get("doc_footer_text") is not None
        else "Confidential — prepared for {{client_name}}"
    )
    data["doc_footer_image"] = data.get("doc_footer_image") or ""
    data["doc_footer_image_position"] = data.get("doc_footer_image_position") or "none"
    data["doc_company_legal_name"] = data.get("doc_company_legal_name") or ""
    data["doc_company_jurisdiction"] = data.get("doc_company_jurisdiction") or ""
    data["doc_company_reg_number"] = data.get("doc_company_reg_number") or ""
    data["doc_vat_number"] = data.get("doc_vat_number") or ""
    data["doc_registered_address"] = data.get("doc_registered_address") or ""
    data["doc_contact_line"] = data.get("doc_contact_line") or ""
    data["tov_learn_from_won"] = bool(1 if data.get("tov_learn_from_won") is None else data.get("tov_learn_from_won"))
    data["tov_banned_phrases"] = data.get("tov_banned_phrases") or ""
    data["tov_uk_english"] = bool(1 if data.get("tov_uk_english") is None else data.get("tov_uk_english"))
    data["require_approval_for_export"] = bool(data.get("require_approval_for_export"))
    data["editors_see_margin"] = bool(1 if data.get("editors_see_margin") is None else data.get("editors_see_margin"))
    return data


def _settings_for_principal(data: Dict[str, Any], principal: Principal) -> Dict[str, Any]:
    """Strip secrets and ops-only fields for everyone but admins. Apply to every settings response."""
    if principal.role != "admin":
        for field in SECRET_FIELDS:
            data[field] = ""
        data["google_credentials_path"] = ""
        data["hubspot_portal_id"] = ""
    return data


@router.get("", response_model=SettingsResponse)
def get_settings(
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    """Retrieve the application settings singleton (secrets masked; sensitive ops fields stripped for non-admins)."""
    row = conn.execute("SELECT * FROM settings WHERE id = 1;").fetchone()
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Settings record not initialized. Run database initialization."
        )
    return _settings_for_principal(_row_to_settings_dict(row), principal)


_BRAND_LEAD_ALLOWED_FIELDS = {
    "agency_name",
    "product_tagline",
    "surface_tone",
    "font_preset",
    "radius_preset",
    "accent_color",
    "accent_dark_color",
    "danger_color",
    "warning_color",
    "success_color",
    "logo_light",
    "logo_dark",
    "tone_of_voice_prompt",
    "weight_won",
    "weight_lost",
    "setup_completed",
    "trial_mode",
    "doc_page_size",
    "doc_different_first_page",
    "doc_cover_show_legal_footer",
    "doc_show_cover_accent_bar",
    "doc_cover_show_tagline",
    "doc_cover_subtitle",
    "doc_show_toc",
    "doc_show_page_numbers",
    "doc_header_text",
    "doc_header_show_client",
    "doc_header_logo",
    "doc_header_image_position",
    "doc_footer_text",
    "doc_footer_image",
    "doc_footer_image_position",
    "doc_company_legal_name",
    "doc_company_jurisdiction",
    "doc_company_reg_number",
    "doc_vat_number",
    "doc_registered_address",
    "doc_contact_line",
    "tov_learn_from_won",
    "tov_banned_phrases",
    "tov_uk_english",
    "require_approval_for_export",
    "editors_see_margin",
}


@router.delete("/sample-data")
def delete_sample_data(
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(require_roles("admin", "brand_lead")),
):
    """Remove the sample prices and documents that came with the app. Edited ones are kept."""
    prices, documents = remove_sample_data(conn)
    conn.execute("UPDATE settings SET trial_mode = 0 WHERE id = 1;")
    conn.commit()
    for doc_id in documents:
        get_vector_store().delete_document(doc_id)
    record_audit_event(conn, principal, "settings.sample_data_removed", "settings", "1", f"Removed {prices} sample prices and {len(documents)} sample documents")
    return {"prices": prices, "documents": len(documents)}


@router.put("", response_model=SettingsResponse)
def update_settings(
    payload: SettingsUpdate,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(require_roles("admin", "brand_lead")),
):
    """Update settings fields and return the updated singleton record.

    - admin: full settings access (LLM keys, endpoints, OAuth, HubSpot, branding, prompts).
    - brand_lead: branding, tone of voice, and RAG weights only.
    - env-managed fields are silently ignored so server environment variables remain authoritative.
    """
    import os
    existing = conn.execute("SELECT * FROM settings WHERE id = 1;").fetchone()
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Settings record not initialized. Run database initialization."
        )

    update_data = payload.model_dump(exclude_unset=True)

    if principal.role == "brand_lead":
        forbidden = [k for k in update_data.keys() if k not in _BRAND_LEAD_ALLOWED_FIELDS]
        if forbidden:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Brand/commercial lead cannot modify admin integration fields: {', '.join(sorted(forbidden))}",
            )

    env_map = {
        "claude_api_key": ("CLAUDE_API_KEY", "ANTHROPIC_API_KEY"),
        "gemini_api_key": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "groq_api_key": ("GROQ_API_KEY",),
        "local_base_url": ("LOCAL_BASE_URL",),
        "local_api_key": ("LOCAL_API_KEY",),
        "hubspot_api_key": ("HUBSPOT_API_KEY",),
        "hubspot_portal_id": ("HUBSPOT_PORTAL_ID",),
    }
    for field, env_names in env_map.items():
        if field in update_data and any(os.environ.get(n, "").strip() for n in env_names):
            update_data.pop(field)

    # Never let a masked echo overwrite the real secret; encrypt real writes when ENCRYPTION_KEY is set.
    changed_secrets = []
    for field in SECRET_FIELDS:
        if field in update_data:
            raw_val = update_data[field] or ""
            if is_masked(raw_val):
                update_data.pop(field)
            else:
                update_data[field] = encrypt_secret(raw_val)
                changed_secrets.append(field)

    if not update_data:
        return _settings_for_principal(_row_to_settings_dict(existing), principal)

    if "local_base_url" in update_data and update_data["local_base_url"]:
        try:
            update_data["local_base_url"] = validate_outbound_url(update_data["local_base_url"], allow_loopback=True)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if "mock_google_export" in update_data and update_data["mock_google_export"] is not None:
        update_data["mock_google_export"] = 1 if update_data["mock_google_export"] else 0
    for bool_col in (
        "setup_completed",
        "trial_mode",
        "doc_different_first_page",
        "doc_cover_show_legal_footer",
        "doc_show_cover_accent_bar",
        "doc_cover_show_tagline",
        "doc_show_toc",
        "doc_show_page_numbers",
        "doc_header_show_client",
        "tov_learn_from_won",
        "tov_uk_english",
    ):
        if bool_col in update_data and update_data[bool_col] is not None:
            update_data[bool_col] = 1 if update_data[bool_col] else 0

    set_clauses = [f"{key} = ?" for key in update_data]
    values = list(update_data.values()) + [1]
    conn.execute(f"UPDATE settings SET {', '.join(set_clauses)} WHERE id = ?;", values)
    conn.commit()

    updated_fields = sorted(k for k in update_data.keys() if k not in SECRET_FIELDS)
    summary_parts = []
    if updated_fields:
        summary_parts.append("fields: " + ", ".join(updated_fields))
    if changed_secrets:
        summary_parts.append("updated secrets: " + ", ".join(changed_secrets))
    record_audit_event(conn, principal, "settings.update", "settings", "1", "; ".join(summary_parts))

    updated = conn.execute("SELECT * FROM settings WHERE id = 1;").fetchone()
    return _settings_for_principal(_row_to_settings_dict(updated), principal)


BRANDING_BUNDLE_FIELDS = (
    "agency_name",
    "product_tagline",
    "surface_tone",
    "font_preset",
    "radius_preset",
    "accent_color",
    "accent_dark_color",
    "danger_color",
    "warning_color",
    "success_color",
    "logo_light",
    "logo_dark",
)

TEMPLATE_BUNDLE_FIELDS = (
    "doc_page_size",
    "doc_different_first_page",
    "doc_cover_show_legal_footer",
    "doc_show_cover_accent_bar",
    "doc_cover_show_tagline",
    "doc_cover_subtitle",
    "doc_show_toc",
    "doc_show_page_numbers",
    "doc_header_text",
    "doc_header_show_client",
    "doc_header_logo",
    "doc_header_image_position",
    "doc_footer_text",
    "doc_footer_image",
    "doc_footer_image_position",
    "doc_company_legal_name",
    "doc_company_jurisdiction",
    "doc_company_reg_number",
    "doc_vat_number",
    "doc_registered_address",
    "doc_contact_line",
)


@router.get("/bundle")
def export_config_bundle(
    include_pricing: bool = True,
    include_boilerplate: bool = True,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(require_roles("admin", "brand_lead")),
):
    """Export a portable JSON configuration bundle.

    Strictly excludes all API keys, OAuth credential paths, HubSpot tokens,
    client RFPs, and user/session tables.
    """
    row = conn.execute("SELECT * FROM settings WHERE id = 1;").fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Settings not initialized.")
    s = dict(row)

    services_rows = conn.execute("SELECT name FROM services ORDER BY name ASC;").fetchall()
    services = [r["name"] for r in services_rows]

    price_items = []
    if include_pricing:
        p_rows = conn.execute(
            """
            SELECT p.description, p.unit, p.amount, s.name AS service_name
            FROM price_items p
            LEFT JOIN services s ON s.id = p.service_id
            ORDER BY p.id ASC;
            """
        ).fetchall()
        price_items = [
            {
                "description": r["description"],
                "unit": r["unit"],
                "amount": float(r["amount"]),
                "service_name": r["service_name"],
            }
            for r in p_rows
        ]

    boilerplate_docs = []
    if include_boilerplate:
        b_rows = conn.execute(
            """
            SELECT id, type, title, content, outcome
            FROM kb_documents
            WHERE type = 'boilerplate'
            ORDER BY id ASC;
            """
        ).fetchall()
        for doc in b_rows:
            svc_names = [
                r["name"]
                for r in conn.execute(
                    """
                    SELECT s.name FROM services s
                    JOIN kb_document_services ks ON ks.service_id = s.id
                    WHERE ks.kb_document_id = ?
                    ORDER BY s.name ASC;
                    """,
                    (doc["id"],),
                ).fetchall()
            ]
            boilerplate_docs.append(
                {
                    "type": doc["type"],
                    "title": doc["title"],
                    "content": doc["content"],
                    "outcome": doc["outcome"] or "n/a",
                    "services": svc_names,
                }
            )

    return {
        "schema_version": 1,
        "branding": {k: (s.get(k) or "") for k in BRANDING_BUNDLE_FIELDS},
        "document_template": {
            k: (
                bool(s.get(k, 1))
                if k in (
                    "doc_different_first_page",
                    "doc_cover_show_legal_footer",
                    "doc_show_cover_accent_bar",
                    "doc_cover_show_tagline",
                    "doc_show_toc",
                    "doc_show_page_numbers",
                    "doc_header_show_client",
                )
                else (s.get(k) or "")
            )
            for k in TEMPLATE_BUNDLE_FIELDS
        },
        "prompts": {
            "system_prompt": s.get("system_prompt") or "",
            "tone_of_voice_prompt": s.get("tone_of_voice_prompt") or "",
        },
        "rag_weights": {
            "weight_won": float(s.get("weight_won") if s.get("weight_won") is not None else 1.25),
            "weight_lost": float(s.get("weight_lost") if s.get("weight_lost") is not None else 0.90),
        },
        "services": services,
        "price_items": price_items,
        "boilerplate_docs": boilerplate_docs,
    }


@router.post("/bundle", response_model=ConfigBundleResponse)
def import_config_bundle(
    payload: ConfigBundleApplyRequest,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(require_roles("admin")),
):
    """Preview or atomically apply a portable configuration bundle.

    Any secret keys mistakenly included in an uploaded JSON file are ignored.
    """
    enforce_endpoint_rate_limit(conn, principal, "bundle_import", "BUNDLE_RATE_LIMIT_PER_MIN", 10)
    bundle = payload.bundle or {}
    if bundle.get("schema_version") != 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported bundle schema_version (expected 1).",
        )

    existing_row = conn.execute("SELECT * FROM settings WHERE id = 1;").fetchone()
    if not existing_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Settings not initialized.")
    existing = dict(existing_row)

    updates = {}
    changes = []

    # 1. Branding (validated through SettingsUpdate rules)
    branding_in = bundle.get("branding") or {}
    allowed_branding = {k: branding_in[k] for k in BRANDING_BUNDLE_FIELDS if k in branding_in}
    if allowed_branding:
        validated = SettingsUpdate(**allowed_branding).model_dump(exclude_unset=True)
        for k, v in validated.items():
            old_val = existing.get(k) or ""
            new_val = v or ""
            if old_val != new_val:
                updates[k] = new_val
                display_old = "(logo)" if k.startswith("logo_") and old_val else (old_val or "default")
                display_new = "(logo)" if k.startswith("logo_") and new_val else (new_val or "default")
                changes.append({"section": "branding", "field": k, "from": display_old, "to": display_new})

    # 1b. Document template (validated through SettingsUpdate rules)
    tpl_in = bundle.get("document_template") or {}
    allowed_tpl = {k: tpl_in[k] for k in TEMPLATE_BUNDLE_FIELDS if k in tpl_in}
    if allowed_tpl:
        validated_tpl = SettingsUpdate(**allowed_tpl).model_dump(exclude_unset=True)
        for k, v in validated_tpl.items():
            if isinstance(v, bool):
                db_val = 1 if v else 0
                if int(existing.get(k) if existing.get(k) is not None else 1) != db_val:
                    updates[k] = db_val
                    changes.append({"section": "document_template", "field": k, "from": str(bool(existing.get(k))), "to": str(v)})
            else:
                old_val = existing.get(k) or ""
                new_val = v or ""
                if old_val != new_val:
                    updates[k] = new_val
                    display_old = "(image)" if k in ("doc_header_logo", "doc_footer_image") and old_val else (old_val or "default")
                    display_new = "(image)" if k in ("doc_header_logo", "doc_footer_image") and new_val else (new_val or "default")
                    changes.append({"section": "document_template", "field": k, "from": display_old, "to": display_new})

    # 2. Prompts
    prompts_in = bundle.get("prompts") or {}
    for k in ("system_prompt", "tone_of_voice_prompt"):
        if k in prompts_in and isinstance(prompts_in[k], str) and len(prompts_in[k].strip()) >= 10:
            new_val = prompts_in[k]
            if (existing.get(k) or "") != new_val:
                updates[k] = new_val
                changes.append({"section": "prompts", "field": k, "from": f"{len(existing.get(k) or '')} chars", "to": f"{len(new_val)} chars"})

    # 3. RAG weights
    rag_in = bundle.get("rag_weights") or {}
    for k in ("weight_won", "weight_lost"):
        if k in rag_in and isinstance(rag_in[k], (int, float)) and not isinstance(rag_in[k], bool) and 0 <= rag_in[k] <= 100:
            new_val = float(rag_in[k])
            old_val = float(existing.get(k) if existing.get(k) is not None else (1.25 if k == "weight_won" else 0.90))
            if abs(old_val - new_val) > 1e-6:
                updates[k] = new_val
                changes.append({"section": "rag_weights", "field": k, "from": str(old_val), "to": str(new_val)})

    # 4. Services diff
    existing_services = {r["name"] for r in conn.execute("SELECT name FROM services;").fetchall()}
    incoming_services = [str(s).strip() for s in (bundle.get("services") or []) if str(s).strip()]
    new_services = [s for s in incoming_services if s not in existing_services and len(s) <= 200]
    if new_services:
        changes.append({"section": "services", "field": "add", "from": str(len(existing_services)), "to": f"+{len(new_services)} ({', '.join(new_services[:4])})"})

    # 5. Price items diff (insert missing by description)
    existing_prices = {r["description"].strip().lower() for r in conn.execute("SELECT description FROM price_items;").fetchall()}
    incoming_prices = bundle.get("price_items") or []
    new_prices = [
        p for p in incoming_prices
        if isinstance(p, dict)
        and str(p.get("description", "")).strip()
        and p.get("unit") in ("day rate", "fixed", "monthly retainer")
        and isinstance(p.get("amount"), (int, float))
        and not isinstance(p.get("amount"), bool)
        and 0 <= p["amount"] <= MAX_MONEY
        and str(p["description"]).strip().lower() not in existing_prices
    ]
    if new_prices:
        changes.append({"section": "price_items", "field": "add", "from": str(len(existing_prices)), "to": f"+{len(new_prices)} items"})

    # 6. Boilerplate docs diff (insert missing by title)
    existing_bp_titles = {r["title"].strip().lower() for r in conn.execute("SELECT title FROM kb_documents WHERE type = 'boilerplate';").fetchall()}
    incoming_bp = bundle.get("boilerplate_docs") or []
    new_bp = [
        d for d in incoming_bp
        if isinstance(d, dict)
        and str(d.get("title", "")).strip()
        and str(d.get("content", "")).strip()
        and str(d["title"]).strip().lower() not in existing_bp_titles
    ]
    if new_bp:
        changes.append({"section": "boilerplate_docs", "field": "add", "from": str(len(existing_bp_titles)), "to": f"+{len(new_bp)} docs"})

    counts = {
        "settings_fields": len(updates),
        "services_added": len(new_services),
        "price_items_added": len(new_prices),
        "boilerplate_added": len(new_bp),
    }

    if payload.preview:
        return {"applied": False, "preview": True, "changes": changes, "counts": counts}

    # Atomic apply inside current transaction
    if updates:
        set_clauses = [f"{k} = ?" for k in updates]
        conn.execute(f"UPDATE settings SET {', '.join(set_clauses)} WHERE id = 1;", list(updates.values()))

    for name in new_services:
        conn.execute("INSERT OR IGNORE INTO services (name) VALUES (?);", (name,))

    svc_map = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM services;").fetchall()}
    for p in new_prices:
        svc_id = svc_map.get(p.get("service_name"))
        conn.execute(
            "INSERT INTO price_items (service_id, description, unit, amount) VALUES (?, ?, ?, ?);",
            (svc_id, str(p["description"]).strip(), p["unit"], float(p["amount"])),
        )

    for doc in new_bp:
        cur = conn.execute(
            "INSERT INTO kb_documents (type, title, content, outcome) VALUES ('boilerplate', ?, ?, 'n/a');",
            (str(doc["title"]).strip(), str(doc["content"]).strip()),
        )
        doc_id = cur.lastrowid
        for svc_name in (doc.get("services") or []):
            sid = svc_map.get(svc_name)
            if sid:
                conn.execute(
                    "INSERT OR IGNORE INTO kb_document_services (kb_document_id, service_id) VALUES (?, ?);",
                    (doc_id, sid),
                )

    conn.commit()
    record_audit_event(
        conn,
        principal,
        "bundle.import",
        "settings",
        "1",
        f"Applied bundle: {counts['settings_fields']} settings, +{counts['services_added']} services, +{counts['price_items_added']} rates, +{counts['boilerplate_added']} boilerplate",
    )
    return {"applied": True, "preview": False, "changes": changes, "counts": counts}


@router.post("/models", response_model=ProviderModelsResponse)
def discover_provider_models(
    payload: ProviderModelsRequest,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(require_roles("admin")),
):
    """Dynamically list available models from the selected provider's API (admin only).

    If api_key is omitted or still masked, the stored secret from SQLite is used server-side
    so secrets never need to be sent back from the browser — except when provider=='local' and
    the caller overrides base_url to a different host (prevents bearer token exfiltration).
    """
    enforce_ai_rate_limit(conn, principal, "models")
    row = conn.execute("SELECT * FROM settings WHERE id = 1;").fetchone()
    stored = dict(row) if row else {}

    provider = payload.provider
    stored_local_url = (stored.get("local_base_url") or DEFAULT_LOCAL_BASE_URL).strip().rstrip("/")
    base_url = (payload.base_url or stored_local_url).strip().rstrip("/")

    raw_key = (payload.api_key or "").strip()
    if not raw_key or is_masked(raw_key):
        # Never forward the stored local_api_key to an overridden arbitrary base_url.
        if provider == "local" and base_url != stored_local_url:
            raw_key = ""
        else:
            key_col = {
                "gemini": "gemini_api_key",
                "claude": "claude_api_key",
                "groq": "groq_api_key",
                "local": "local_api_key",
            }.get(provider)
            from app.services.crypto import decrypt_secret
            raw_key = decrypt_secret(stored.get(key_col) or "") if key_col else ""

    models, source, error = list_provider_models(provider=provider, api_key=raw_key, base_url=base_url)
    return {
        "provider": provider,
        "models": models,
        "source": source,
        "error": error,
    }
