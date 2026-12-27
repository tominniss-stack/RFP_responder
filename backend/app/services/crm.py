"""Strictly READ-ONLY CRM adapter layer (HTTP GET only).

Supported providers for reading deal metadata into an RFP workspace:
  - hubspot    (HUBSPOT_API_KEY)
  - salesforce (SALESFORCE_INSTANCE_URL + SALESFORCE_ACCESS_TOKEN)
  - pipedrive  (PIPEDRIVE_DOMAIN + PIPEDRIVE_API_TOKEN)
  - zoho       (ZOHO_CRM_API_URL + ZOHO_CRM_ACCESS_TOKEN)

By policy, NO adapter in this module ever sends POST, PUT, PATCH, or DELETE to a CRM.
Every outbound URL is validated with allow_loopback=False and routed through _SAFE_OPENER.
When live credentials are unset or dry_run=True is passed, a sample preview payload is
returned alongside the exact GET endpoint without making any outbound network call.
"""

import json
import os
import re
import sqlite3
from typing import Any, Dict, List
import urllib.error
import urllib.request

from app.services.hubspot import fetch_hubspot_deal, get_hubspot_config
from app.services.llm import _SAFE_OPENER, validate_outbound_url
from app.services.salesforce import fetch_salesforce_opportunity, get_salesforce_config

_NUMERIC_ID_RE = re.compile(r"^\d{1,24}$")


def list_crm_providers(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    hs = get_hubspot_config(conn)
    sf = get_salesforce_config()
    pd_domain = os.environ.get("PIPEDRIVE_DOMAIN", "").strip()
    pd_token = os.environ.get("PIPEDRIVE_API_TOKEN", "").strip()
    zh_url = os.environ.get("ZOHO_CRM_API_URL", "").strip()
    zh_token = os.environ.get("ZOHO_CRM_ACCESS_TOKEN", "").strip()
    return [
        {
            "id": "hubspot",
            "label": "HubSpot",
            "read_only": True,
            "http_method": "GET",
            "configured": bool(hs.get("api_key")),
            "mode": "live" if hs.get("api_key") else "dry_run",
            "env_vars": ["HUBSPOT_API_KEY", "HUBSPOT_PORTAL_ID"],
        },
        {
            "id": "salesforce",
            "label": "Salesforce",
            "read_only": True,
            "http_method": "GET",
            "configured": bool(sf.get("instance_url") and sf.get("access_token")),
            "mode": "live" if (sf.get("instance_url") and sf.get("access_token")) else "dry_run",
            "env_vars": ["SALESFORCE_INSTANCE_URL", "SALESFORCE_ACCESS_TOKEN"],
        },
        {
            "id": "pipedrive",
            "label": "Pipedrive",
            "read_only": True,
            "http_method": "GET",
            "configured": bool(pd_domain and pd_token),
            "mode": "live" if (pd_domain and pd_token) else "dry_run",
            "env_vars": ["PIPEDRIVE_DOMAIN", "PIPEDRIVE_API_TOKEN"],
        },
        {
            "id": "zoho",
            "label": "Zoho CRM",
            "read_only": True,
            "http_method": "GET",
            "configured": bool(zh_url and zh_token),
            "mode": "live" if (zh_url and zh_token) else "dry_run",
            "env_vars": ["ZOHO_CRM_API_URL", "ZOHO_CRM_ACCESS_TOKEN"],
        },
    ]


def _fetch_pipedrive_deal(deal_id: str, dry_run: bool) -> Dict[str, Any]:
    clean_id = (deal_id or "").strip()
    if not clean_id or not _NUMERIC_ID_RE.fullmatch(clean_id):
        return {"ok": False, "provider": "pipedrive", "read_only": True, "http_method": "GET", "reason": "Invalid Pipedrive deal ID (expected numeric ID)."}
    domain = os.environ.get("PIPEDRIVE_DOMAIN", "").strip().rstrip("/")
    token = os.environ.get("PIPEDRIVE_API_TOKEN", "").strip()
    base = (domain if domain.startswith(("http://", "https://")) else f"https://{domain}") if domain else "https://<company>.pipedrive.com"
    endpoint = f"{base}/api/v1/deals/{clean_id}"
    if dry_run or not domain or not token:
        return {
            "ok": True,
            "provider": "pipedrive",
            "read_only": True,
            "http_method": "GET",
            "mode": "dry_run",
            "external_id": clean_id,
            "endpoint": endpoint,
            "snapshot": {"deal_name": f"Sample Pipedrive Deal #{clean_id}", "stage": "Proposal Made", "value_gbp": None, "close_date": None},
            "reason": "Dry-run preview (read-only GET; PIPEDRIVE_DOMAIN / PIPEDRIVE_API_TOKEN unset or dry_run=true).",
        }
    try:
        clean_base = validate_outbound_url(base, allow_loopback=False)
    except ValueError as exc:
        return {"ok": False, "provider": "pipedrive", "read_only": True, "reason": f"Unsafe Pipedrive URL: {exc}"}
    req = urllib.request.Request(
        f"{clean_base}/api/v1/deals/{clean_id}",
        headers={"Accept": "application/json", "x-api-token": token},
        method="GET",
    )
    try:
        with _SAFE_OPENER.open(req, timeout=15.0) as resp:
            data = (json.loads(resp.read().decode("utf-8")) or {}).get("data") or {}
            return {
                "ok": True,
                "provider": "pipedrive",
                "read_only": True,
                "http_method": "GET",
                "mode": "live",
                "external_id": clean_id,
                "snapshot": {
                    "deal_name": data.get("title") or "",
                    "stage": data.get("status") or "",
                    "value_gbp": float(data["value"]) if data.get("value") is not None else None,
                    "close_date": data.get("expected_close_date") or None,
                },
            }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "provider": "pipedrive", "read_only": True, "mode": "live", "reason": str(exc)}


def _fetch_zoho_deal(deal_id: str, dry_run: bool) -> Dict[str, Any]:
    clean_id = (deal_id or "").strip()
    if not clean_id or not _NUMERIC_ID_RE.fullmatch(clean_id):
        return {"ok": False, "provider": "zoho", "read_only": True, "http_method": "GET", "reason": "Invalid Zoho CRM deal ID (expected numeric ID)."}
    base = os.environ.get("ZOHO_CRM_API_URL", "").strip().rstrip("/")
    token = os.environ.get("ZOHO_CRM_ACCESS_TOKEN", "").strip()
    endpoint = f"{base or 'https://www.zohoapis.eu'}/crm/v6/Deals/{clean_id}"
    if dry_run or not base or not token:
        return {
            "ok": True,
            "provider": "zoho",
            "read_only": True,
            "http_method": "GET",
            "mode": "dry_run",
            "external_id": clean_id,
            "endpoint": endpoint,
            "snapshot": {"deal_name": f"Sample Zoho Deal #{clean_id}", "stage": "Proposal/Price Quote", "value_gbp": None, "close_date": None},
            "reason": "Dry-run preview (read-only GET; ZOHO_CRM_API_URL / ZOHO_CRM_ACCESS_TOKEN unset or dry_run=true).",
        }
    try:
        clean_base = validate_outbound_url(base, allow_loopback=False)
    except ValueError as exc:
        return {"ok": False, "provider": "zoho", "read_only": True, "reason": f"Unsafe Zoho URL: {exc}"}
    req = urllib.request.Request(
        f"{clean_base}/crm/v6/Deals/{clean_id}",
        headers={"Accept": "application/json", "Authorization": f"Zoho-oauthtoken {token}"},
        method="GET",
    )
    try:
        with _SAFE_OPENER.open(req, timeout=15.0) as resp:
            items = (json.loads(resp.read().decode("utf-8")) or {}).get("data") or []
            rec = items[0] if items else {}
            return {
                "ok": True,
                "provider": "zoho",
                "read_only": True,
                "http_method": "GET",
                "mode": "live",
                "external_id": clean_id,
                "snapshot": {
                    "deal_name": rec.get("Deal_Name") or "",
                    "stage": rec.get("Stage") or "",
                    "value_gbp": float(rec["Amount"]) if rec.get("Amount") is not None else None,
                    "close_date": rec.get("Closing_Date") or None,
                },
            }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "provider": "zoho", "read_only": True, "mode": "live", "reason": str(exc)}


def fetch_crm_deal(
    conn: sqlite3.Connection,
    provider: str,
    external_id: str,
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Read-only lookup across HubSpot, Salesforce, Pipedrive, or Zoho CRM."""
    p = (provider or "").strip().lower()
    if p == "hubspot":
        return fetch_hubspot_deal(conn, external_id, dry_run=dry_run)
    if p == "salesforce":
        return fetch_salesforce_opportunity(external_id, dry_run=dry_run)
    if p == "pipedrive":
        return _fetch_pipedrive_deal(external_id, dry_run=dry_run)
    if p == "zoho":
        return _fetch_zoho_deal(external_id, dry_run=dry_run)
    raise ValueError(f"Unsupported read-only CRM provider '{provider}'. Supported: hubspot, salesforce, pipedrive, zoho.")
