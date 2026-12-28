#!/usr/bin/env python3
"""Deployment preflight diagnostics for RFP Response Assistant.

Validates runtime dependencies, security configuration, filesystem writability,
SPA build presence, and read-only CRM env-var pairing without ever printing secrets.

Usage:
  python3 scripts/preflight.py
  python3 scripts/preflight.py --env-file .env
"""

import argparse
import os
import sys
import tempfile
from pathlib import Path
from typing import List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path) -> None:
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        os.environ.setdefault(k, v)


def _check_dir_writable(label: str, path: Path) -> Tuple[str, str, str]:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=str(path), prefix=".preflight_", delete=True):
            pass
        return ("PASS", label, f"writable ({path})")
    except OSError as exc:
        return ("FAIL", label, f"not writable ({path}): {exc}")


def run_checks(docker: bool = False) -> List[Tuple[str, str, str]]:
    checks: List[Tuple[str, str, str]] = []
    add = lambda level, name, msg: checks.append((level, name, msg))

    # 1. Runtime modules
    required_mods = [
        "fastapi", "starlette", "pydantic", "uvicorn", "httpx", "dotenv",
        "anyio", "cryptography", "pdfplumber", "docx", "reportlab",
        "svglib.svglib", "defusedxml.ElementTree",
    ]
    missing = []
    for mod in required_mods:
        try:
            __import__(mod)
        except Exception:
            missing.append(mod)
    if docker:
        add("PASS", "Runtime dependencies", "skipped: installed in the image")
    elif missing:
        add("FAIL", "Runtime dependencies", f"missing: {', '.join(missing)}")
    else:
        add("PASS", "Runtime dependencies", f"{len(required_mods)}/{len(required_mods)} modules importable")

    # 2. APP_ENV & AUTH_MODE
    is_prod = os.environ.get("APP_ENV", os.environ.get("ENV", "")).strip().lower() == "production"
    auth_mode = os.environ.get("AUTH_MODE", "disabled").strip().lower() or "disabled"
    add("INFO", "APP_ENV", "production" if is_prod else os.environ.get("APP_ENV", "development"))

    if is_prod and auth_mode == "disabled" and os.environ.get("ALLOW_UNAUTHENTICATED_PROD", "") != "1":
        add("FAIL", "AUTH_MODE", "disabled is refused in production (set local, clerk, auth0, or okta)")
    elif auth_mode not in ("disabled", "local", "clerk", "auth0", "okta"):
        add("FAIL", "AUTH_MODE", f"'{auth_mode}' is not recognised; use local, clerk, auth0 or okta. The app refuses to start.")
    elif auth_mode != "disabled":
        add("PASS", "AUTH_MODE", auth_mode)
    else:
        add("WARN", "AUTH_MODE", "disabled (development/demo only)")

    if auth_mode == "local":
        if os.environ.get("BOOTSTRAP_TOKEN", "").strip():
            add("PASS", "BOOTSTRAP_TOKEN", "set (needed once to create the first administrator)")
        else:
            add("WARN" if is_prod else "INFO", "BOOTSTRAP_TOKEN",
                "unset: the first administrator cannot be created in production until it is set (fine once an admin exists)")

    # 3. OIDC required vars
    if auth_mode == "clerk":
        for v in ("CLERK_ISSUER", "CLERK_AUDIENCE"):
            add("PASS" if os.environ.get(v, "").strip() else "FAIL", v, "set" if os.environ.get(v, "").strip() else "missing")
        if os.environ.get("CLERK_ORG_ID", "").strip():
            add("PASS", "CLERK_ORG_ID", "set (only members of this organisation can sign in)")
        else:
            add("WARN", "CLERK_ORG_ID",
                "unset: org:admin / org:member roles are ignored, so accounts need their own role claim to get in")
    elif auth_mode == "auth0":
        for v in ("AUTH0_DOMAIN", "AUTH0_AUDIENCE"):
            add("PASS" if os.environ.get(v, "").strip() else "FAIL", v, "set" if os.environ.get(v, "").strip() else "missing")
    elif auth_mode == "okta":
        for v in ("OKTA_ISSUER", "OKTA_AUDIENCE"):
            add("PASS" if os.environ.get(v, "").strip() else "FAIL", v, "set" if os.environ.get(v, "").strip() else "missing")

    if auth_mode in ("clerk", "auth0", "okta"):
        if os.environ.get("SSO_DEFAULT_ROLE", "").strip().lower() == "viewer":
            add("WARN", "SSO_DEFAULT_ROLE", "viewer: everyone your provider signs in can read every bid and approve proposals")
        else:
            add("INFO", "SSO_DEFAULT_ROLE", "unset: accounts without a role claim are refused")

    # 4. ENCRYPTION_KEY validity (never prints the key)
    enc_key = os.environ.get("ENCRYPTION_KEY", "").strip()
    if not enc_key:
        add("WARN" if is_prod else "INFO", "ENCRYPTION_KEY", "unset (secrets stored unencrypted in SQLite)")
    else:
        try:
            from cryptography.fernet import Fernet
            Fernet(enc_key.encode("utf-8"))
            add("PASS", "ENCRYPTION_KEY", "valid 32-byte url-safe base64 Fernet key")
        except Exception as exc:
            add("FAIL", "ENCRYPTION_KEY", f"invalid Fernet key: {exc}")

    # 5. Cookies & proxy
    default_secure = "true" if is_prod else "false"
    cookie_secure = os.environ.get("COOKIE_SECURE", default_secure).strip().lower() in ("1", "true", "yes")
    cookie_samesite = os.environ.get("COOKIE_SAMESITE", "lax").strip().lower()
    if cookie_samesite == "none" and not cookie_secure:
        add("FAIL", "Cookie flags", "COOKIE_SAMESITE=none requires COOKIE_SECURE=true")
    elif is_prod and not cookie_secure:
        add("WARN", "Cookie flags", "COOKIE_SECURE=false in production (OK only for local HTTP)")
    else:
        add("PASS", "Cookie flags", f"Secure={cookie_secure}, SameSite={cookie_samesite}")

    trust_proxy = os.environ.get("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes")
    add("PASS" if (not is_prod or trust_proxy) else "WARN", "TRUST_PROXY", "enabled" if trust_proxy else "disabled (enable behind Caddy/Nginx/PaaS)")
    ip_header = os.environ.get("CLIENT_IP_HEADER", "").strip()
    hops = os.environ.get("TRUST_PROXY_HOPS", "").strip() or "1"
    if ip_header and not trust_proxy:
        add("WARN", "Visitor address", f"CLIENT_IP_HEADER={ip_header} is ignored until TRUST_PROXY=1")
    elif not hops.isdigit() or int(hops) < 1:
        add("FAIL", "Visitor address", f"TRUST_PROXY_HOPS='{hops}' must be a whole number of 1 or more")
    elif trust_proxy:
        add("PASS", "Visitor address", f"from {ip_header}" if ip_header else f"from X-Forwarded-For, {hops} proxy hop(s)")

    # 6. Storage directories
    data_dir = os.environ.get("DATA_DIR", "").strip()
    db_path = Path(os.environ.get("DATABASE_PATH") or (Path(data_dir) / "rfp_assistant.db" if data_dir else REPO_ROOT / "backend" / "data" / "rfp_assistant.db"))
    up_dir = Path(os.environ.get("UPLOAD_DIR") or (Path(data_dir) / "uploads" if data_dir else REPO_ROOT / "backend" / "data" / "uploads"))
    log_dir = Path(os.environ.get("LOG_DIR") or (Path(data_dir) / "logs" if data_dir else REPO_ROOT / "backend" / "logs"))
    if docker:
        add("PASS", "Storage directories", f"skipped: {db_path.parent} is inside the container, on the Compose volume")
    else:
        checks.append(_check_dir_writable("Database directory", db_path.parent))
        checks.append(_check_dir_writable("Uploads directory", up_dir))
        checks.append(_check_dir_writable("Logs directory", log_dir))

    # 7. SPA frontend bundle (when SERVE_FRONTEND=1)
    if not docker and os.environ.get("SERVE_FRONTEND", "").strip().lower() in ("1", "true", "yes"):
        explicit = os.environ.get("STATIC_DIR", "").strip()
        candidates = [Path(explicit)] if explicit else [REPO_ROOT / "backend" / "static", REPO_ROOT / "static", REPO_ROOT / "frontend" / "dist"]
        found = next((c for c in candidates if (c / "index.html").is_file()), None)
        add("PASS" if found else "FAIL", "Frontend SPA bundle", str(found) if found else f"index.html not found in {[str(c) for c in candidates]}")

    # 8. Read-only CRM env-var pairing check
    crm_pairs = [
        ("Salesforce", ("SALESFORCE_INSTANCE_URL", "SALESFORCE_ACCESS_TOKEN")),
        ("Pipedrive", ("PIPEDRIVE_DOMAIN", "PIPEDRIVE_API_TOKEN")),
        ("Zoho CRM", ("ZOHO_CRM_API_URL", "ZOHO_CRM_ACCESS_TOKEN")),
    ]
    for label, (a, b) in crm_pairs:
        ha, hb = bool(os.environ.get(a, "").strip()), bool(os.environ.get(b, "").strip())
        if ha and hb:
            add("PASS", f"CRM {label} (read-only)", "configured (GET only)")
        elif ha or hb:
            add("WARN", f"CRM {label} (read-only)", f"partial config: both {a} and {b} required")

    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description="Preflight readiness check for RFP Response Assistant.")
    parser.add_argument("--env-file", help="Optional .env file to load before running checks")
    parser.add_argument("--docker", action="store_true", help="The app will run in Docker: skip checks of packages and folders that are inside the image")
    args = parser.parse_args()
    if args.env_file:
        p = Path(args.env_file)
        if not p.is_file():
            print(f"[FAIL] env file not found: {p}", file=sys.stderr)
            return 1
        _load_env_file(p)

    checks = run_checks(docker=args.docker)
    fails = 0
    warns = 0
    for level, name, msg in checks:
        print(f"[{level:<4}] {name:<26} {msg}")
        if level == "FAIL":
            fails += 1
        elif level == "WARN":
            warns += 1
    print(f"\nPreflight complete: {fails} blocker(s), {warns} warning(s).")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
