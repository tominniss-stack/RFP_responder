"""Salesforce CRM Read-Only Opportunity Adapter.

Strictly READ-ONLY (HTTP GET only). Never creates, updates, deletes, or alters
any Salesforce record. Configured via environment variables:
  - SALESFORCE_INSTANCE_URL (e.g. https://your-org.my.salesforce.com)
  - SALESFORCE_ACCESS_TOKEN (OAuth 2.0 Bearer token with read-only scope)
"""

import json
import logging
import os
import re
from typing import Any, Dict
import urllib.error
import urllib.request

from app.services.llm import _SAFE_OPENER, validate_outbound_url

logger = logging.getLogger(__name__)

_SF_ID_RE = re.compile(r"^[A-Za-z0-9]{15,18}$")


def get_salesforce_config() -> Dict[str, str]:
    return {
        "instance_url": os.environ.get("SALESFORCE_INSTANCE_URL", "").strip().rstrip("/"),
        "access_token": os.environ.get("SALESFORCE_ACCESS_TOKEN", "").strip(),
    }


def fetch_salesforce_opportunity(
    opportunity_id: str,
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Fetch a read-only snapshot of a Salesforce Opportunity via HTTP GET."""
    clean_id = (opportunity_id or "").strip()
    if not clean_id or not _SF_ID_RE.fullmatch(clean_id):
        return {
            "ok": False,
            "provider": "salesforce",
            "read_only": True,
            "http_method": "GET",
            "reason": "Invalid Salesforce Opportunity ID format (expected 15 or 18 alphanumeric chars).",
            "opportunity_id": clean_id,
        }

    cfg = get_salesforce_config()
    endpoint = f"{cfg['instance_url'] or 'https://<instance>.my.salesforce.com'}/services/data/v59.0/sobjects/Opportunity/{clean_id}?fields=Id,Name,StageName,Amount,CloseDate"

    if dry_run or not cfg["instance_url"] or not cfg["access_token"]:
        return {
            "ok": True,
            "provider": "salesforce",
            "read_only": True,
            "http_method": "GET",
            "mode": "dry_run",
            "opportunity_id": clean_id,
            "endpoint": endpoint,
            "snapshot": {
                "deal_name": f"Sample Salesforce Opportunity {clean_id}",
                "stage": "Proposal/Price Quote",
                "value_gbp": None,
                "close_date": None,
            },
            "reason": "Dry-run preview (read-only GET; SALESFORCE_INSTANCE_URL / SALESFORCE_ACCESS_TOKEN unset or dry_run=true).",
        }

    try:
        clean_base = validate_outbound_url(cfg["instance_url"], allow_loopback=False)
    except ValueError as exc:
        return {"ok": False, "provider": "salesforce", "read_only": True, "mode": "live", "opportunity_id": clean_id, "reason": f"Unsafe instance URL: {exc}"}

    url = f"{clean_base}/services/data/v59.0/sobjects/Opportunity/{clean_id}?fields=Id,Name,StageName,Amount,CloseDate"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {cfg['access_token']}",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with _SAFE_OPENER.open(req, timeout=15.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            amt = body.get("Amount")
            return {
                "ok": True,
                "provider": "salesforce",
                "read_only": True,
                "http_method": "GET",
                "mode": "live",
                "opportunity_id": clean_id,
                "snapshot": {
                    "deal_name": body.get("Name") or "",
                    "stage": body.get("StageName") or "",
                    "value_gbp": float(amt) if amt is not None else None,
                    "close_date": body.get("CloseDate") or None,
                },
            }
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        logger.warning("Salesforce read-only GET failed (%s): %s", exc.code, detail)
        return {"ok": False, "provider": "salesforce", "read_only": True, "mode": "live", "opportunity_id": clean_id, "reason": f"HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("Salesforce read-only GET error: %s", exc)
        return {"ok": False, "provider": "salesforce", "read_only": True, "mode": "live", "opportunity_id": clean_id, "reason": str(exc)}
