"""HubSpot CRM Read-Only Integration Service.

Strictly READ-ONLY (HTTP GET only). Never creates, updates, deletes, or modifies
any HubSpot deal, contact, or company record.
"""

import json
import logging
import os
import re
import sqlite3
from typing import Any, Dict
import urllib.error
import urllib.request

from app.services.crypto import decrypt_secret
from app.services.llm import _SAFE_OPENER

logger = logging.getLogger(__name__)

_DEAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def get_hubspot_config(conn: sqlite3.Connection) -> Dict[str, str]:
    """Fetch HubSpot read-only configuration (env vars override SQLite settings)."""
    env_key = os.environ.get("HUBSPOT_API_KEY", "").strip()
    env_portal = os.environ.get("HUBSPOT_PORTAL_ID", "").strip()
    row = conn.execute("SELECT hubspot_api_key, hubspot_portal_id FROM settings WHERE id = 1;").fetchone()
    db_key = decrypt_secret(row["hubspot_api_key"] or "") if row else ""
    db_portal = (row["hubspot_portal_id"] or "") if row else ""
    return {
        "api_key": env_key or db_key,
        "portal_id": env_portal or db_portal,
    }


def fetch_hubspot_deal(
    conn: sqlite3.Connection,
    deal_id: str,
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Fetch a read-only snapshot of a HubSpot deal via HTTP GET.

    If no live HUBSPOT_API_KEY is configured or dry_run=True, returns a clearly
    labelled dry-run preview without making any outbound network call.
    """
    clean_id = (deal_id or "").strip()
    if not clean_id or not _DEAL_ID_RE.fullmatch(clean_id):
        return {
            "ok": False,
            "provider": "hubspot",
            "read_only": True,
            "http_method": "GET",
            "reason": "Invalid hubspot_deal_id format.",
            "deal_id": clean_id,
        }

    url = (
        f"https://api.hubapi.com/crm/v3/objects/deals/{clean_id}"
        "?properties=dealname,dealstage,amount,closedate"
    )
    cfg = get_hubspot_config(conn)
    api_key = cfg.get("api_key", "").strip()

    if dry_run or not api_key:
        return {
            "ok": True,
            "provider": "hubspot",
            "read_only": True,
            "http_method": "GET",
            "mode": "dry_run",
            "deal_id": clean_id,
            "endpoint": url,
            "snapshot": {
                "deal_name": f"Sample HubSpot Deal #{clean_id}",
                "stage": "presentationscheduled",
                "value_gbp": None,
                "close_date": None,
            },
            "reason": "Dry-run preview (read-only GET; no live token configured or dry_run=true).",
        }

    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with _SAFE_OPENER.open(req, timeout=10.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            props = body.get("properties") or {}
            amt = props.get("amount")
            return {
                "ok": True,
                "provider": "hubspot",
                "read_only": True,
                "http_method": "GET",
                "mode": "live",
                "deal_id": clean_id,
                "snapshot": {
                    "deal_name": props.get("dealname") or "",
                    "stage": props.get("dealstage") or "",
                    "value_gbp": float(amt) if amt not in (None, "") else None,
                    "close_date": (props.get("closedate") or "")[:10] or None,
                },
            }
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        logger.warning("HubSpot read-only GET failed for deal %s (%s): %s", clean_id, exc.code, detail)
        return {"ok": False, "provider": "hubspot", "read_only": True, "mode": "live", "deal_id": clean_id, "reason": f"HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("HubSpot read-only GET error for deal %s: %s", clean_id, exc)
        return {"ok": False, "provider": "hubspot", "read_only": True, "mode": "live", "deal_id": clean_id, "reason": str(exc)}
