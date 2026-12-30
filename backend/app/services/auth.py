"""Unified authentication, SSO (Clerk / Auth0 / Okta OIDC), RBAC, and audit logging.

Controlled by the AUTH_MODE environment variable:
  - disabled (default): single-operator local mode, synthetic admin principal.
  - local:    email/password auth with stdlib scrypt hashing, SHA-256 hashed opaque
              server-side sessions in SQLite, HttpOnly + SameSite=Lax cookies, and
              sliding-window login rate limiting.
  - clerk:    RS256 JWT verification via Clerk JWKS endpoint (CLERK_ISSUER).
  - auth0:    RS256 JWT verification via Auth0 JWKS endpoint (AUTH0_DOMAIN / AUTH0_AUDIENCE).
  - okta:     RS256 JWT verification via Okta JWKS endpoint (OKTA_ISSUER / OKTA_AUDIENCE).
              (For SAML 2.0 enterprise SSO, terminate SAML at the Okta OIDC bridge or add
              python3-saml ACS routes emitting the same Principal object.)
"""

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Depends, HTTPException, Request, status

from app.database import get_db

SESSION_COOKIE_NAME = "rfp_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days
DEVICE_COOKIE_NAME = "rfp_device"
DEVICE_TTL_SECONDS = 60 * 60 * 24 * 180  # 180 days
_MAX_DEVICES_PER_USER = 20
PASSWORD_RESET_TTL_SECONDS = 60 * 60 * 24  # 1 day
SUPPORTED_AUTH_MODES = ("disabled", "local", "clerk", "auth0", "okta")
VALID_ROLES = ("admin", "brand_lead", "editor", "viewer")

# Login brute-force throttle (per 5 minutes):
#   - (ip, email): 8 failed attempts
#   - ip across all emails (password-spray guard): 20 failed attempts
#   - email across all IPs (distributed brute-force guard): after 10 failed attempts every connection gets
#     only 2, so whoever is guessing is stopped but the owner can still sign in from somewhere new;
#     after 60 nobody new gets in. An administrator's reset link works even then.
#   - a browser that person has signed in from before: 8 failed attempts, counted on its own, so
#     somebody else's guesses can't lock them out
# "ip" is one connection: an IPv6 connection owns a whole /64 of addresses, and a site often a /48.
_LOGIN_WINDOW_SECONDS = 300.0
_LOGIN_MAX_ATTEMPTS = 8
_LOGIN_IP_MAX_ATTEMPTS = 20
_LOGIN_IPV6_SITE_MAX_ATTEMPTS = 100
_LOGIN_EMAIL_BUSY_ATTEMPTS = 10
_LOGIN_MAX_ATTEMPTS_WHEN_BUSY = 2
_LOGIN_EMAIL_MAX_ATTEMPTS = 60

# JWKS cache: {jwks_url: (fetched_at_epoch, keys_list)}
_jwks_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_JWKS_TTL_SECONDS = 600.0


@dataclass(frozen=True)
class Principal:
    user_id: Optional[int]
    email: str
    full_name: str
    role: str
    provider: str
    external_sub: Optional[str] = None

    @property
    def identity(self) -> str:
        """What stays the same for this person. With company sign-in, their email address can change."""
        return f"{self.provider}:{self.external_sub}" if self.external_sub else self.email

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.user_id,
            "email": self.email,
            "full_name": self.full_name,
            "role": self.role,
            "provider": self.provider,
        }


def get_auth_mode() -> str:
    """Return the configured login mode. A misspelt value is an error, never a reason to drop the login."""
    mode = os.environ.get("AUTH_MODE", "").strip().lower() or "disabled"
    if mode not in SUPPORTED_AUTH_MODES:
        raise RuntimeError(f"AUTH_MODE='{mode}' is not recognised. Use one of: {', '.join(SUPPORTED_AUTH_MODES)}.")
    return mode


def get_provider_label(mode: Optional[str] = None) -> str:
    m = mode or get_auth_mode()
    return {
        "disabled": "Disabled (single-operator local)",
        "local": "Local email & password",
        "clerk": "Clerk (OIDC JWT)",
        "auth0": "Auth0 (OIDC JWT)",
        "okta": "Okta (OIDC JWT)",
    }.get(m, m)


def get_sso_config(mode: Optional[str] = None) -> Dict[str, str]:
    m = mode or get_auth_mode()
    if m == "clerk":
        issuer = os.environ.get("CLERK_ISSUER", "").strip().rstrip("/")
        audience = os.environ.get("CLERK_AUDIENCE", "").strip()
        jwks_url = os.environ.get("CLERK_JWKS_URL", "").strip() or (f"{issuer}/.well-known/jwks.json" if issuer else "")
        return {"issuer": issuer, "audience": audience, "jwks_url": jwks_url}
    if m == "auth0":
        domain = os.environ.get("AUTH0_DOMAIN", "").strip().replace("https://", "").rstrip("/")
        issuer = f"https://{domain}/" if domain else ""
        audience = os.environ.get("AUTH0_AUDIENCE", "").strip()
        jwks_url = f"https://{domain}/.well-known/jwks.json" if domain else ""
        return {"issuer": issuer, "audience": audience, "jwks_url": jwks_url}
    if m == "okta":
        issuer = os.environ.get("OKTA_ISSUER", "").strip().rstrip("/")
        audience = os.environ.get("OKTA_AUDIENCE", "").strip()
        jwks_url = f"{issuer}/v1/keys" if issuer else ""
        return {"issuer": issuer, "audience": audience, "jwks_url": jwks_url}
    return {"issuer": "", "audience": "", "jwks_url": ""}


def is_sso_configured(mode: Optional[str] = None) -> bool:
    m = mode or get_auth_mode()
    if m in ("clerk", "auth0", "okta"):
        cfg = get_sso_config(m)
        return bool(cfg["issuer"] and cfg["jwks_url"])
    return False


# ---------------------------------------------------------------------------
# Password Hashing (stdlib scrypt — memory-hard, zero external deps)
# ---------------------------------------------------------------------------

# OWASP's 16 MiB setting. Its 128 MiB one is as strong, but a few sign-ins at once would fill a small server.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 5
_SCRYPT_PREFIX = f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}$"
_OLD_SCRYPT_PREFIX = "scrypt$16384$8$1$"  # used before, with a fifth of the work
# Each check takes 16 MB, and Linux keeps that much for every thread that has ever made one. So a rush of
# sign-ins queues for the same few threads instead of filling a small server. Requests over the web are
# also held at app.password_gate first, so the waiting doesn't use up the threads other requests need.
_SCRYPT_THREADS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="scrypt")
_SCRYPT_SEMAPHORE = threading.BoundedSemaphore(8)


def _scrypt_derive(
    password: str, salt: bytes, n: int = _SCRYPT_N, r: int = _SCRYPT_R, p: int = _SCRYPT_P, dklen: int = 32
) -> bytes:
    if not _SCRYPT_SEMAPHORE.acquire(timeout=2.0):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sign-in is busy right now. Please wait a moment and try again.",
        )
    try:
        if hasattr(hashlib, "scrypt"):
            return _SCRYPT_THREADS.submit(
                hashlib.scrypt, password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen
            ).result()
        from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
        kdf = Scrypt(salt=salt, length=dklen, n=n, r=r, p=p)
        return _SCRYPT_THREADS.submit(kdf.derive, password.encode("utf-8")).result()
    finally:
        _SCRYPT_SEMAPHORE.release()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{_SCRYPT_PREFIX}{salt.hex()}${_scrypt_derive(password, salt).hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash or not stored_hash.startswith("scrypt$"):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6:
        return False
    _, n_s, r_s, p_s, salt_hex, expected_hex = parts
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
        computed = _scrypt_derive(password, salt=salt, n=int(n_s), r=int(r_s), p=int(p_s), dklen=len(expected))
    except ValueError:
        return False
    return hmac.compare_digest(computed, expected)


def verify_login_password(password: str, stored_hash: str) -> bool:
    """Check a password at sign-in. A wrong one always costs the same work, whether the account is missing,
    has no password or still has an older hash, so the time taken doesn't show which accounts exist."""
    if verify_password(password, stored_hash):
        return True
    done = 1 if stored_hash.startswith(_OLD_SCRYPT_PREFIX) else _SCRYPT_P if stored_hash.startswith(_SCRYPT_PREFIX) else 0
    if done < _SCRYPT_P:
        _scrypt_derive(password, bytes(16), p=_SCRYPT_P - done)
    return False


def upgrade_password_hash(conn: sqlite3.Connection, user_id: int, password: str, stored_hash: str) -> None:
    """Replace a hash made with older settings, now that the password is known to be right."""
    if not stored_hash.startswith(_SCRYPT_PREFIX):
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ? AND password_hash = ?;",
            (hash_password(password), user_id, stored_hash),
        )
        conn.commit()


# Compared after dropping spaces, dots, dashes, and digits and symbols at either end, and reading 0 as o, @ as a and so on.
_COMMON_PASSWORDS = frozenset("""
    password passwort passphrase pass word login logon signin user username admin administrator root guest owner manager
    default temp temporary changeme change secret private secure security access letmein welcome hello helloworld hi
    test testing tester demo example sample qwerty qwertz azerty abc abcd abcdef computer internet server system windows
    google facebook apple samsung microsoft office work company agency business marketing proposal tender bid
    my your new the this is me one love iloveyou loveyou lovely forever family friends mother father baby babygirl
    monkey dragon tiger lion eagle horse dolphin butterfly shadow master killer hunter ranger ninja phoenix matrix
    superman batman spiderman starwars pokemon football soccer baseball basketball hockey tennis cricket golf rugby
    liverpool arsenal chelsea everton tottenham rangers celtic barcelona juventus yankees london england scotland
    michael jennifer jordan michelle charlie ashley daniel jessica thomas robert matthew andrew joshua george nicole
    summer winter spring autumn january february march april may june july august september october november december
    monday tuesday wednesday thursday friday saturday sunday sunshine flower rainbow princess angel jesus blessed heaven
    chocolate cookie cheese banana orange purple yellow silver golden diamond ginger pepper coffee
    mustang ferrari mercedes porsche corvette harley money freedom whatever nothing trustno trustnoone
""".split())
_LOOKALIKES = str.maketrans("@43105$7", "aaeiosst")
_RUNS = [
    run
    for row in ("01234567890", "abcdefghijklmnopqrstuvwxyz", "qwertyuiop", "asdfghjkl", "zxcvbnm", "!@#$%^&*()", "1q2w3e4r5t6y7u8i9o0p", "1qaz2wsx3edc4rfv5tgb6yhn7ujm")
    for run in (row, row[::-1])
]
_NOT_LETTERS = "0123456789!\"#$%&'()*+,/:;<=>?@[\\]^`{|}~£€"


def _is_keyboard_pattern(text: str) -> bool:
    """Whether text is nothing but runs like 1234, qwerty or cba, each at least three long."""
    start = 0
    while start < len(text):
        length = next((n for n in range(min(30, len(text) - start), 2, -1) if any(text[start:start + n] in run for run in _RUNS)), 0)
        if not length:
            return False
        start += length
    return True


def is_easy_to_guess(password: str, email: str = "", full_name: str = "") -> bool:
    """Whether a new password is one of the first things an attacker would try for this person."""
    text = re.sub(r"[\s._-]", "", password.lower())
    core = text.strip(_NOT_LETTERS)
    if len(set(text)) < 5 or (text.isdigit() and len(text) < 12) or _is_keyboard_pattern(text) or (core and _is_keyboard_pattern(core)):
        return True
    known = _COMMON_PASSWORDS | {w for w in re.split(r"[\W\d_]+", f"{email} {full_name}".lower()) if len(w) > 2}
    readings = (core.translate(_LOOKALIKES), text.translate(_LOOKALIKES).strip(_NOT_LETTERS), re.sub(r"[^a-z]", "", core))
    for word in readings:
        # One known word, or two together, such as "adminpassword"
        if word in known or any(word[:i] in known and word[i:] in known for i in range(1, len(word))):
            return True
    return False


# ---------------------------------------------------------------------------
# Session Tokens (opaque random token; SHA-256 hash stored in SQLite)
# ---------------------------------------------------------------------------

def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token)
    expires_at = time.time() + SESSION_TTL_SECONDS
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?);",
        (token_hash, user_id, expires_at),
    )
    conn.commit()
    return raw_token


def delete_session(conn: sqlite3.Connection, raw_token: str) -> None:
    if not raw_token:
        return
    conn.execute("DELETE FROM sessions WHERE token_hash = ?;", (_hash_token(raw_token),))
    conn.commit()


def lookup_session(conn: sqlite3.Connection, raw_token: str) -> Optional[Principal]:
    if not raw_token:
        return None
    row = conn.execute(
        """
        SELECT u.id, u.email, u.full_name, u.role, u.provider, u.external_sub, s.expires_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ?;
        """,
        (_hash_token(raw_token),),
    ).fetchone()
    if not row:
        return None
    if float(row["expires_at"]) < time.time():
        conn.execute("DELETE FROM sessions WHERE token_hash = ?;", (_hash_token(raw_token),))
        conn.commit()
        return None
    return Principal(
        user_id=row["id"],
        email=row["email"],
        full_name=row["full_name"] or "",
        role=row["role"],
        provider=row["provider"] or "local",
        external_sub=row["external_sub"],
    )


# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------

def set_password(conn: sqlite3.Connection, user_id: int, password_hash: str) -> None:
    """Store a new password and sign the user out everywhere. The caller commits."""
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?;", (password_hash, user_id))
    for table in ("sessions", "known_devices", "password_resets"):
        conn.execute(f"DELETE FROM {table} WHERE user_id = ?;", (user_id,))


def create_password_reset(conn: sqlite3.Connection, user_id: int) -> str:
    """Return a one-time token for choosing a new password. It replaces any earlier one for this user."""
    raw_token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT OR REPLACE INTO password_resets (token_hash, user_id, expires_at) VALUES (?, ?, ?);",
        (_hash_token(raw_token), user_id, time.time() + PASSWORD_RESET_TTL_SECONDS),
    )
    conn.commit()
    return raw_token


def find_password_reset(conn: sqlite3.Connection, raw_token: str) -> Optional[sqlite3.Row]:
    """The user a reset token belongs to, or None when it is wrong, used or expired."""
    return conn.execute(
        """
        SELECT u.id, u.email, u.full_name, u.role FROM password_resets r JOIN users u ON u.id = r.user_id
        WHERE r.token_hash = ? AND r.expires_at > ?;
        """,
        (_hash_token(raw_token), time.time()),
    ).fetchone()


# ---------------------------------------------------------------------------
# Login Rate Limiter
# ---------------------------------------------------------------------------

def _address_groups(ip: str) -> List[Tuple[str, int]]:
    """The networks an address is counted under, narrowest first, with the failures allowed from each."""
    with_port = re.fullmatch(r"\[([^\]]+)\](?::\d+)?|([\d.]+):\d+", ip)  # some proxies add the port
    bare = (with_port.group(1) or with_port.group(2)) if with_port else ip
    try:
        address = ipaddress.ip_address(bare)
    except ValueError:
        return [(ip[:64], _LOGIN_IP_MAX_ATTEMPTS)]
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.version == 4:
        return [(str(address), _LOGIN_IP_MAX_ATTEMPTS)]
    return [
        (str(ipaddress.IPv6Network((int(address), 64), strict=False)), _LOGIN_IP_MAX_ATTEMPTS),
        (str(ipaddress.IPv6Network((int(address), 48), strict=False)), _LOGIN_IPV6_SITE_MAX_ATTEMPTS),
    ]


def _login_buckets(ip: str, email: str, device_hash: str = "") -> List[Tuple[str, int]]:
    """The limits an attempt counts towards. Keys in _own_keys belong to this visitor and this email alone."""
    if device_hash:
        return [(f"login_device:{device_hash}:{email}", _LOGIN_MAX_ATTEMPTS)]
    groups = _address_groups(ip)
    buckets = [(f"login:{network}:{email}", _LOGIN_MAX_ATTEMPTS) for network, _ in groups]
    buckets += [(f"login_ip:{network}", limit) for network, limit in groups]
    if email:
        buckets.append((f"login_email:{email}", _LOGIN_EMAIL_MAX_ATTEMPTS))
    return buckets


def _own_keys(buckets: List[Tuple[str, int]]) -> List[str]:
    return [key for key, _ in buckets if key.startswith(("login:", "login_device:"))]


def _known_device(conn: sqlite3.Connection, raw_token: str, email: str) -> str:
    """The device's hash when this person has signed in from it before, otherwise an empty string."""
    if not raw_token:
        return ""
    token_hash = _hash_token(raw_token)
    known = conn.execute(
        """
        SELECT 1 FROM known_devices d JOIN users u ON u.id = d.user_id
        WHERE d.token_hash = ? AND lower(u.email) = ? AND d.expires_at > ?;
        """,
        (token_hash, email, time.time()),
    ).fetchone()
    return token_hash if known else ""


def remember_device(conn: sqlite3.Connection, user_id: int, previous_token: str = "") -> str:
    """Record the browser a user just signed in from and return its new token.

    A browser several people use stays known to each of them.
    """
    now = time.time()
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token)
    if previous_token:
        conn.execute("UPDATE known_devices SET token_hash = ? WHERE token_hash = ?;", (token_hash, _hash_token(previous_token)))
    conn.execute(
        "INSERT OR REPLACE INTO known_devices (token_hash, user_id, expires_at) VALUES (?, ?, ?);",
        (token_hash, user_id, now + DEVICE_TTL_SECONDS),
    )
    conn.execute(
        """
        DELETE FROM known_devices WHERE expires_at < ? OR (user_id = ? AND token_hash NOT IN (
            SELECT token_hash FROM known_devices WHERE user_id = ? ORDER BY expires_at DESC LIMIT ?
        ));
        """,
        (now, user_id, user_id, _MAX_DEVICES_PER_USER),
    )
    conn.commit()
    return raw_token


def reserve_login_attempt(ip: str, email: str, conn: sqlite3.Connection, device_token: str = "") -> Optional[List[int]]:
    """Count this attempt against every login limit before the password is checked.

    Returns the reserved row ids, or None when a limit has been reached. Checking and counting happen in
    one write transaction, so simultaneous guesses cannot all pass before any of them is recorded.
    """
    now = time.time()
    conn.commit()
    conn.execute("BEGIN IMMEDIATE;")
    try:
        buckets = _login_buckets(ip, email, _known_device(conn, device_token, email))
        used = {
            key: conn.execute(
                "SELECT COUNT(*) FROM rate_limit_events WHERE bucket = ? AND created_at > ?;",
                (key, now - _LOGIN_WINDOW_SECONDS),
            ).fetchone()[0]
            for key, _ in buckets
        }
        busy = used.get(f"login_email:{email}", 0) >= _LOGIN_EMAIL_BUSY_ATTEMPTS
        if any(used[key] >= limit for key, limit in buckets) or (
            busy and any(used[key] >= _LOGIN_MAX_ATTEMPTS_WHEN_BUSY for key in _own_keys(buckets))
        ):
            conn.rollback()
            return None
        reserved = [
            conn.execute("INSERT INTO rate_limit_events (bucket, created_at) VALUES (?, ?);", (key, now)).lastrowid
            for key, _ in buckets
        ]
        conn.execute("DELETE FROM rate_limit_events WHERE created_at < ?;", (now - _LOGIN_WINDOW_SECONDS * 2,))
        conn.commit()
        return reserved
    except Exception:
        conn.rollback()
        raise


def release_login_attempt(
    ip: str, email: str, reserved: List[int], conn: sqlite3.Connection, device_token: str = ""
) -> None:
    """After a correct password, forget this attempt and this visitor's earlier failures for the email.

    Other failures still count towards the per-IP and per-email limits, so attackers cannot reset those
    with a burner login.
    """
    own = _own_keys(_login_buckets(ip, email, _known_device(conn, device_token, email)))
    conn.executemany("DELETE FROM rate_limit_events WHERE id = ?;", [(i,) for i in reserved])
    conn.executemany("DELETE FROM rate_limit_events WHERE bucket = ?;", [(key,) for key in own])
    conn.commit()


def enforce_endpoint_rate_limit(
    conn: sqlite3.Connection,
    principal: Principal,
    action: str,
    limit_env: str,
    default_limit: int,
    window: float = 60.0,
) -> None:
    """Shared SQLite-backed per-user rate limiter for expensive endpoints (uploads, exports, AI)."""
    is_mock_or_test = os.environ.get("MOCK_LLM") == "1" or os.environ.get("TEST_MODE") == "1"
    enforced = (
        os.environ.get("ENFORCE_RATE_LIMIT") == "1"
        or os.environ.get("ENFORCE_AI_RATE_LIMIT") == "1"
    )
    if is_mock_or_test and not enforced:
        return
    try:
        limit = max(1, int(os.environ.get(limit_env, str(default_limit))))
    except ValueError:
        limit = default_limit
    now = time.time()
    bucket = f"rl:{action}:{principal.identity.lower()}"
    try:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM rate_limit_events WHERE bucket = ? AND created_at > ?;",
            (bucket, now - window),
        ).fetchone()[0]
        if int(cnt) >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for {action} ({limit} requests/{int(window)}s). Please pause briefly and try again.",
            )
        conn.execute("INSERT INTO rate_limit_events (bucket, created_at) VALUES (?, ?);", (bucket, now))
        conn.execute("DELETE FROM rate_limit_events WHERE created_at < ?;", (now - max(600.0, window * 2),))
        conn.commit()
    except sqlite3.OperationalError:
        pass


def enforce_ai_rate_limit(conn: sqlite3.Connection, principal: Principal, action: str = "ai") -> None:
    """Shared SQLite-backed AI cost rate limiter (per user/email per 60s window)."""
    enforce_endpoint_rate_limit(conn, principal, f"ai:{action}", "AI_RATE_LIMIT_PER_MIN", 60, window=60.0)


def enforce_ip_rate_limit(
    conn: sqlite3.Connection,
    ip: str,
    action: str,
    limit_env: str,
    default_limit: int,
    window: float = 300.0,
) -> None:
    """Shared SQLite-backed per-IP/network rate limiter for unauthenticated auth helper routes."""
    is_mock_or_test = os.environ.get("MOCK_LLM") == "1" or os.environ.get("TEST_MODE") == "1"
    enforced = (
        os.environ.get("ENFORCE_RATE_LIMIT") == "1"
        or os.environ.get("ENFORCE_AI_RATE_LIMIT") == "1"
    )
    if is_mock_or_test and not enforced:
        return
    try:
        limit = max(1, int(os.environ.get(limit_env, str(default_limit))))
    except ValueError:
        limit = default_limit
    now = time.time()
    network = _address_groups(ip)[0][0]
    bucket = f"iprl:{action}:{network}"
    try:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM rate_limit_events WHERE bucket = ? AND created_at > ?;",
            (bucket, now - window),
        ).fetchone()[0]
        if int(cnt) >= limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests from this connection. Please wait a few minutes and try again.",
            )
        conn.execute("INSERT INTO rate_limit_events (bucket, created_at) VALUES (?, ?);", (bucket, now))
        conn.execute("DELETE FROM rate_limit_events WHERE created_at < ?;", (now - max(600.0, window * 2),))
        conn.commit()
    except sqlite3.OperationalError:
        pass


# ---------------------------------------------------------------------------
# RS256 JWKS Verification (Clerk / Auth0 / Okta) via cryptography
# ---------------------------------------------------------------------------

def _b64url_decode(segment: str) -> bytes:
    padding = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _fetch_jwks(jwks_url: str) -> List[Dict[str, Any]]:
    now = time.time()
    cached = _jwks_cache.get(jwks_url)
    if cached and now - cached[0] < _JWKS_TTL_SECONDS:
        return cached[1]
    from app.services.llm import _SAFE_OPENER, validate_outbound_url
    try:
        clean_url = validate_outbound_url(jwks_url, allow_loopback=False)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Unsafe identity provider JWKS URL: {exc}",
        ) from exc
    req = urllib.request.Request(clean_url, headers={"Accept": "application/json"}, method="GET")
    try:
        with _SAFE_OPENER.open(req, timeout=8.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Unable to fetch identity provider JWKS: {exc}",
        ) from exc
    keys = body.get("keys", [])
    if not isinstance(keys, list) or not keys:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Identity provider JWKS returned no signing keys.",
        )
    _jwks_cache[jwks_url] = (now, keys)
    return keys


def verify_oidc_jwt(token: str, mode: str, jwks_override: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Verify an RS256 JWT against the configured OIDC provider's JWKS and claims."""
    cfg = get_sso_config(mode)
    if not cfg["issuer"] or (not cfg["jwks_url"] and jwks_override is None):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"AUTH_MODE={mode} is missing required issuer/JWKS environment configuration.",
        )

    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed bearer token.")

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        signature = _b64url_decode(sig_b64)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token encoding.") from exc

    if header.get("alg") != "RS256":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unsupported JWT signing algorithm.")

    kid = header.get("kid")
    keys = jwks_override if jwks_override is not None else _fetch_jwks(cfg["jwks_url"])
    rsa_keys = [k for k in keys if k.get("kty") == "RSA"]
    if kid:
        jwk = next((k for k in rsa_keys if k.get("kid") == kid), None)
    elif len(rsa_keys) == 1:
        jwk = rsa_keys[0]
    else:
        jwk = None
    if not jwk:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No matching signing key found.")

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    try:
        n = int.from_bytes(_b64url_decode(jwk["n"]), "big")
        e = int.from_bytes(_b64url_decode(jwk["e"]), "big")
        pub_key = rsa.RSAPublicNumbers(e, n).public_key()
        if pub_key.key_size < 2048:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Signing key strength insufficient (minimum 2048-bit RSA).",
            )
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        pub_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
    except (KeyError, ValueError, InvalidSignature) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token signature.") from exc

    now = time.time()
    exp = claims.get("exp")
    try:
        exp_f = float(exp) if exp is not None else None
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token expiry claim.") from exc
    if exp_f is None or exp_f < now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has expired.")
    nbf = claims.get("nbf")
    if nbf is not None:
        try:
            nbf_f = float(nbf)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token nbf claim.") from exc
        if nbf_f > now + 30:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token is not yet valid.")

    expected_iss = cfg["issuer"].rstrip("/")
    actual_iss = str(claims.get("iss", "")).rstrip("/")
    if actual_iss != expected_iss:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token issuer mismatch.")

    expected_aud = cfg["audience"]
    if not expected_aud and mode in ("clerk", "auth0", "okta") and os.environ.get("OIDC_ALLOW_MISSING_AUDIENCE") != "1":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"AUTH_MODE={mode} requires {mode.upper()}_AUDIENCE to be configured.",
        )
    if expected_aud:
        aud = claims.get("aud")
        aud_list = aud if isinstance(aud, list) else ([aud] if aud else [])
        if expected_aud not in aud_list:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token audience mismatch.")

    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token is missing subject (sub) claim.")

    return claims


_EXACT_ADMIN_ROLES = {"admin", "administrator", "superadmin", "org:admin", "rfp_admin", "rfp-admin"}
_EXACT_BRAND_LEAD_ROLES = {
    "brand_lead", "brand-lead", "brand lead",
    "commercial_lead", "commercial-lead", "commercial lead",
    "marketing_lead", "marketing-lead", "marketing lead",
}
_EXACT_EDITOR_ROLES = {"editor", "writer", "bid_writer", "bid-writer", "org:member", "rfp_editor", "rfp-editor"}
_EXACT_VIEWER_ROLES = {"viewer", "reviewer", "rfp_viewer", "rfp-viewer"}


# Clerk organisation roles describe a user's role inside *some* Clerk organisation. Anyone who
# can sign up to the Clerk instance may be able to create an organisation of their own, so these
# roles only count when the token's organisation is the one pinned with CLERK_ORG_ID.
_ORG_SCOPED_ROLES = {"org:admin", "org:member"}


def pinned_clerk_org_id() -> str:
    return os.environ.get("CLERK_ORG_ID", "").strip()


def _token_org_id(claims: Dict[str, Any]) -> str:
    org_id = claims.get("org_id")
    if not org_id and isinstance(claims.get("o"), dict):  # Clerk session token v2
        org_id = claims["o"].get("id")
    return str(org_id or "").strip()


def _token_org_role(claims: Dict[str, Any]) -> Any:
    if claims.get("org_role"):
        return claims["org_role"]
    if isinstance(claims.get("o"), dict) and claims["o"].get("rol"):  # v2 drops the "org:" prefix
        return f"org:{claims['o']['rol']}"
    return None


def token_in_pinned_org(claims: Dict[str, Any]) -> bool:
    pinned = pinned_clerk_org_id()
    if not pinned:
        return False
    return hmac.compare_digest(_token_org_id(claims).encode("utf-8"), pinned.encode("utf-8"))


def _map_role_from_claims(claims: Dict[str, Any]) -> Optional[str]:
    """Strictly match exact normalised role strings/groups; None when the token names no known role."""
    org_trusted = token_in_pinned_org(claims)
    raw = (
        claims.get("role")
        or (_token_org_role(claims) if org_trusted else None)
        or claims.get("https://rfp-assistant/role")
        or ""
    )
    if isinstance(raw, list):
        candidates = [str(item).lower().strip() for item in raw]
    else:
        candidates = [str(raw).lower().strip()] if raw else []
    if not org_trusted:
        candidates = [c for c in candidates if c not in _ORG_SCOPED_ROLES]

    for c in candidates:
        if c in _EXACT_ADMIN_ROLES:
            return "admin"
    for c in candidates:
        if c in _EXACT_BRAND_LEAD_ROLES:
            return "brand_lead"
    for c in candidates:
        if c in _EXACT_EDITOR_ROLES:
            return "editor"
    for c in candidates:
        if c in _EXACT_VIEWER_ROLES:
            return "viewer"

    groups = claims.get("groups") or []
    if isinstance(groups, list):
        norm_groups = {str(g).lower().strip() for g in groups if isinstance(g, str)}
        if not org_trusted:
            norm_groups -= _ORG_SCOPED_ROLES
        if norm_groups & _EXACT_ADMIN_ROLES:
            return "admin"
        if norm_groups & _EXACT_BRAND_LEAD_ROLES:
            return "brand_lead"
        if norm_groups & _EXACT_EDITOR_ROLES:
            return "editor"
        if norm_groups & _EXACT_VIEWER_ROLES:
            return "viewer"
    return None


def resolve_sso_role(claims: Dict[str, Any], mode: str) -> Optional[str]:
    """Role for a verified SSO token, or None to refuse it.

    A valid token only proves the identity provider knows this person. Viewers can read every bid and
    approve proposals, so access needs a role claim, membership of the pinned Clerk organisation, or an
    explicit SSO_DEFAULT_ROLE=viewer.
    """
    role = _map_role_from_claims(claims)
    if role:
        return role
    if mode == "clerk" and token_in_pinned_org(claims):
        return "viewer"
    if os.environ.get("SSO_DEFAULT_ROLE", "").strip().lower() == "viewer":
        return "viewer"
    return None


# ---------------------------------------------------------------------------
# FastAPI Dependencies (RBAC)
# ---------------------------------------------------------------------------

def get_current_principal(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
) -> Principal:
    mode = get_auth_mode()
    if mode == "disabled":
        return Principal(
            user_id=None,
            email="local-operator",
            full_name="Local Operator",
            role="admin",
            provider="disabled",
        )

    if mode == "local":
        raw_token = request.cookies.get(SESSION_COOKIE_NAME, "")
        if not raw_token:
            auth_header = request.headers.get("Authorization", "")
            if auth_header.lower().startswith("bearer "):
                raw_token = auth_header[7:].strip()
        principal = lookup_session(conn, raw_token)
        if not principal:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
        return principal

    # OIDC bearer providers: clerk | auth0 | okta
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Bearer token required for AUTH_MODE={mode}.",
        )
    token = auth_header[7:].strip()
    claims = verify_oidc_jwt(token, mode)
    if mode == "clerk" and pinned_clerk_org_id() and not token_in_pinned_org(claims):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is not signed in to the organisation this workspace belongs to.",
        )
    sub = str(claims.get("sub") or "").strip()
    email = str(claims.get("email") or claims.get("preferred_username") or sub or "unknown")
    full_name = str(claims.get("name") or email)
    if "email_verified" in claims:
        ev = claims.get("email_verified")
        is_verified = ev is True or (isinstance(ev, str) and ev.strip().lower() == "true")
        if not is_verified:
            email = f"{email} (unverified)"  # it may be a colleague's, so never show or record it as if it were theirs
    role = resolve_sso_role(claims, mode)
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has no role in this workspace. Ask an administrator to assign one in your identity provider.",
        )
    return Principal(
        user_id=None,
        email=email,
        full_name=full_name,
        role=role,
        provider=mode,
        external_sub=sub,
    )


def require_roles(*allowed_roles: str):
    def _checker(principal: Principal = Depends(get_current_principal)) -> Principal:
        if principal.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions. Required role: {', '.join(allowed_roles)}.",
            )
        return principal
    return _checker


# ---------------------------------------------------------------------------
# Append-Only Audit Log
# ---------------------------------------------------------------------------

def record_rfp_contributor(
    conn: sqlite3.Connection,
    rfp_id: int,
    actor: Optional[Principal],
    *,
    invalidate_approval: bool = False,
    reason: str = "",
) -> None:
    """Append actor to rfps.contributors_json for Segregation of Duties (and optionally reset approval)."""
    if not actor or not actor.email:
        return
    cur_c = conn.execute(
        "SELECT COALESCE(contributors_json, '[]'), COALESCE(approval_status, 'draft') FROM rfps WHERE id = ?;",
        (rfp_id,),
    ).fetchone()
    if not cur_c:
        return
    try:
        contribs = {str(e).strip().lower() for e in json.loads(cur_c[0] or "[]") if str(e).strip()}
    except Exception:
        contribs = set()
    contribs |= {actor.email.lower(), actor.identity.lower()}
    conn.execute(
        "UPDATE rfps SET last_edited_by = ?, contributors_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
        (actor.email, json.dumps(sorted(contribs)), rfp_id),
    )
    if invalidate_approval and cur_c[1] == "approved":
        conn.execute(
            "UPDATE rfps SET approval_status = 'in_review', approved_by = '', approved_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
            (rfp_id,),
        )
        record_audit_event(conn, actor, "rfp.approval_invalidated", "rfp", str(rfp_id), reason or "Edited after approval")


def record_audit_event(
    conn: sqlite3.Connection,
    actor: Optional[Principal],
    action: str,
    target_type: str = "",
    target_id: str = "",
    summary: str = "",
) -> None:
    actor_email = actor.email if actor else "system"
    actor_role = actor.role if actor else "admin"
    conn.execute(
        """
        INSERT INTO audit_log (actor_email, actor_role, action, target_type, target_id, summary)
        VALUES (?, ?, ?, ?, ?, ?);
        """,
        (actor_email, actor_role, action, target_type, str(target_id), summary[:500]),
    )
    conn.commit()
