"""Authentication, user management, SSO status, and audit log API routes."""

import hmac
import os
import sqlite3
import time
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.database import get_db
from app.schemas import (
    AuditLogEntry,
    AuthBootstrapRequest,
    AuthLoginRequest,
    AuthStatusResponse,
    PasswordChangeRequest,
    PasswordResetCheck,
    PasswordResetLink,
    PasswordResetRequest,
    UserCreateRequest,
    UserResponse,
)
from app.services.auth import (
    DEVICE_COOKIE_NAME,
    DEVICE_TTL_SECONDS,
    PASSWORD_RESET_TTL_SECONDS,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    Principal,
    create_password_reset,
    create_session,
    delete_session,
    enforce_ip_rate_limit,
    find_password_reset,
    get_auth_mode,
    get_current_principal,
    get_provider_label,
    get_sso_config,
    hash_password,
    is_easy_to_guess,
    is_sso_configured,
    lookup_session,
    record_audit_event,
    release_login_attempt,
    remember_device,
    require_roles,
    reserve_login_attempt,
    set_password,
    upgrade_password_hash,
    verify_login_password,
    verify_password,
)
from app.services.crypto import encryption_enabled

router = APIRouter(prefix="/auth", tags=["Auth & Security"])


def _is_production() -> bool:
    return os.environ.get("APP_ENV", os.environ.get("ENV", "")).strip().lower() == "production"


def _bootstrap_token_required() -> bool:
    """First-run admin creation needs BOOTSTRAP_TOKEN when one is set, and always in production."""
    return bool(os.environ.get("BOOTSTRAP_TOKEN", "").strip()) or _is_production()


def _check_bootstrap_token(supplied: str) -> None:
    expected = os.environ.get("BOOTSTRAP_TOKEN", "").strip()
    if not expected:
        if _is_production():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Set BOOTSTRAP_TOKEN on the server to create the first administrator in production.",
            )
        return
    if len(expected) < 16:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="BOOTSTRAP_TOKEN on the server is too short; use at least 16 random characters.",
        )
    if not hmac.compare_digest((supplied or "").strip().encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid setup token.")


def _require_good_password(password: str, email: str, full_name: str) -> None:
    if is_easy_to_guess(password, email, full_name):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="That password is too easy to guess. Avoid common words, keyboard patterns, names and email addresses. "
            "Three or four unrelated words work well.",
        )


def _header_values(request: Request, name: str) -> List[str]:
    return [v.strip() for line in request.headers.getlist(name) for v in line.split(",") if v.strip()]


def _client_ip(request: Request) -> str:
    """The visitor's address, used for the per-address login limit.

    Values are read from the right because proxies add theirs after anything the visitor sent.
    """
    if os.environ.get("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes"):
        host_header = os.environ.get("CLIENT_IP_HEADER", "").strip()
        named = _header_values(request, host_header) if host_header else []
        if named:
            return named[-1]
        forwarded = _header_values(request, "x-forwarded-for")
        if forwarded:
            try:
                hops = max(1, int(os.environ.get("TRUST_PROXY_HOPS", "1")))
            except ValueError:
                hops = 1
            return forwarded[-min(len(forwarded), hops)]
    return request.client.host if request.client else "unknown"


def _cookie_flags() -> dict:
    is_prod = os.environ.get("APP_ENV", os.environ.get("ENV", "")).strip().lower() == "production"
    default_secure = "true" if is_prod else "false"
    secure_cookie = os.environ.get("COOKIE_SECURE", default_secure).lower() in ("1", "true", "yes")
    samesite = os.environ.get("COOKIE_SAMESITE", "lax").strip().lower()
    if samesite not in ("lax", "strict", "none"):
        samesite = "lax"
    # Browsers reject SameSite=None without Secure; fail safe to lax if misconfigured
    if samesite == "none" and not secure_cookie:
        samesite = "lax"
    return {"httponly": True, "samesite": samesite, "secure": secure_cookie, "path": "/"}


def _sign_in(request: Request, response: Response, conn: sqlite3.Connection, user_id: int) -> None:
    """Start a session, and remember this browser so other people's wrong passwords can't block it."""
    flags = _cookie_flags()
    session = create_session(conn, user_id)
    device = remember_device(conn, user_id, request.cookies.get(DEVICE_COOKIE_NAME, ""))
    response.set_cookie(key=SESSION_COOKIE_NAME, value=session, max_age=SESSION_TTL_SECONDS, **flags)
    response.set_cookie(key=DEVICE_COOKIE_NAME, value=device, max_age=DEVICE_TTL_SECONDS, **flags)


@router.get("/status", response_model=AuthStatusResponse)
def auth_status(request: Request, conn: sqlite3.Connection = Depends(get_db)):
    """Return active auth mode, current session status, encryption status, and SSO hints."""
    mode = get_auth_mode()
    user_count = conn.execute("SELECT COUNT(*) FROM users;").fetchone()[0]
    needs_bootstrap = mode == "local" and user_count == 0
    sso_cfg = get_sso_config(mode)

    authenticated = False
    user_payload = None

    if mode == "disabled":
        authenticated = True
        user_payload = {
            "id": None,
            "email": "local-operator",
            "full_name": "Local Operator",
            "role": "admin",
            "provider": "disabled",
        }
    elif mode == "local":
        raw_token = request.cookies.get(SESSION_COOKIE_NAME, "")
        principal = lookup_session(conn, raw_token)
        if principal:
            authenticated = True
            user_payload = principal.to_dict()
    else:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            try:
                principal = get_current_principal(request, conn)
                authenticated = True
                user_payload = principal.to_dict()
            except HTTPException:
                authenticated = False

    return {
        "auth_mode": mode,
        "provider_label": get_provider_label(mode),
        "authenticated": authenticated,
        "needs_bootstrap": needs_bootstrap,
        "bootstrap_token_required": needs_bootstrap and _bootstrap_token_required(),
        "sso_configured": is_sso_configured(mode),
        "sso_issuer": sso_cfg["issuer"] if sso_cfg else "",
        "encryption_enabled": encryption_enabled(),
        "user": user_payload,
    }


@router.post("/bootstrap", status_code=status.HTTP_201_CREATED)
def bootstrap_admin(
    payload: AuthBootstrapRequest,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
):
    """Create the initial administrator account when AUTH_MODE=local and no users exist."""
    if get_auth_mode() != "local":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bootstrap is only available when AUTH_MODE=local.",
        )
    enforce_ip_rate_limit(conn, _client_ip(request), "bootstrap", "BOOTSTRAP_RATE_LIMIT_PER_5M", 10, window=300.0)
    # Without this, whoever reaches a freshly deployed instance first becomes its administrator.
    _check_bootstrap_token(payload.bootstrap_token)
    email = payload.email.strip().lower()
    _require_good_password(payload.password, email, payload.full_name)
    pw_hash = hash_password(payload.password)
    conn.commit()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        user_count = conn.execute("SELECT COUNT(*) FROM users;").fetchone()[0]
        if user_count > 0:
            conn.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An administrator account already exists.",
            )
        cur = conn.execute(
            """
            INSERT INTO users (email, full_name, password_hash, role, provider)
            VALUES (?, ?, ?, 'admin', 'local');
            """,
            (email, payload.full_name.strip() or email, pw_hash),
        )
        user_id = cur.lastrowid
        conn.commit()
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise

    _sign_in(request, response, conn, user_id)
    principal = Principal(user_id=user_id, email=email, full_name=payload.full_name.strip() or email, role="admin", provider="local")
    record_audit_event(conn, principal, "auth.bootstrap", "user", str(user_id), f"Initial admin {email} created")
    return {"user": principal.to_dict()}


@router.post("/login")
def login(
    payload: AuthLoginRequest,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
):
    """Authenticate a local user and issue an HttpOnly session cookie."""
    if get_auth_mode() != "local":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password login is only enabled when AUTH_MODE=local.",
        )

    ip = _client_ip(request)
    email = payload.email.strip().lower()
    device = request.cookies.get(DEVICE_COOKIE_NAME, "")
    reserved = reserve_login_attempt(ip, email, conn, device)
    if reserved is None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please wait a few minutes and try again.",
        )

    row = conn.execute("SELECT * FROM users WHERE lower(email) = ?;", (email,)).fetchone()
    pw_hash = (row["password_hash"] or "") if row else ""
    try:
        password_ok = verify_login_password(payload.password, pw_hash)
    except HTTPException:
        release_login_attempt(ip, email, reserved, conn, device)  # too busy to check, so it isn't a wrong guess
        raise
    if not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    release_login_attempt(ip, email, reserved, conn, device)
    upgrade_password_hash(conn, row["id"], payload.password, pw_hash)
    _sign_in(request, response, conn, row["id"])
    principal = Principal(
        user_id=row["id"],
        email=row["email"],
        full_name=row["full_name"] or "",
        role=row["role"],
        provider="local",
    )
    record_audit_event(conn, principal, "auth.login", "user", str(row["id"]), f"Signed in via local auth from {ip}")
    return {"user": principal.to_dict()}


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
):
    raw_token = request.cookies.get(SESSION_COOKIE_NAME, "")
    principal = lookup_session(conn, raw_token) if raw_token else None
    delete_session(conn, raw_token)
    flags = _cookie_flags()
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path=flags["path"],
        secure=flags["secure"],
        samesite=flags["samesite"],
        httponly=flags["httponly"],
    )
    if principal:
        record_audit_event(conn, principal, "auth.logout", "user", str(principal.user_id or ""), "Signed out")
    return {"success": True}


def _require_local_mode() -> None:
    if get_auth_mode() != "local":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Passwords are managed by your sign-in provider, not by this app.",
        )


@router.post("/password")
def change_password(
    payload: PasswordChangeRequest,
    request: Request,
    response: Response,
    principal: Principal = Depends(get_current_principal),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Change your own password. Every other session of yours is signed out."""
    _require_local_mode()
    ip, email, device = _client_ip(request), principal.email.lower(), request.cookies.get(DEVICE_COOKIE_NAME, "")
    # Counted like a sign-in, so an unattended browser can't be used to guess the password.
    reserved = reserve_login_attempt(ip, email, conn, device)
    if reserved is None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many wrong passwords. Please wait a few minutes and try again.",
        )
    row = conn.execute("SELECT password_hash FROM users WHERE id = ?;", (principal.user_id,)).fetchone()
    try:
        password_ok = bool(row) and verify_password(payload.current_password, row["password_hash"] or "")
    except HTTPException:
        release_login_attempt(ip, email, reserved, conn, device)  # too busy to check, so it isn't a wrong guess
        raise
    if not password_ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Your current password is not correct.")
    release_login_attempt(ip, email, reserved, conn, device)
    _require_good_password(payload.new_password, principal.email, principal.full_name)
    set_password(conn, principal.user_id, hash_password(payload.new_password))
    _sign_in(request, response, conn, principal.user_id)
    record_audit_event(conn, principal, "auth.password_change", "user", str(principal.user_id), "Changed own password")
    return {"success": True}


@router.post("/users/{user_id}/password-reset", response_model=PasswordResetLink, status_code=status.HTTP_201_CREATED)
def create_reset_link(
    user_id: int,
    principal: Principal = Depends(require_roles("admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Create a one-time token an administrator can pass on, so the user can choose a new password."""
    _require_local_mode()
    target = conn.execute("SELECT id, email FROM users WHERE id = ?;", (user_id,)).fetchone()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    token = create_password_reset(conn, user_id)
    record_audit_event(conn, principal, "auth.password_reset_link", "user", str(user_id), f"Created a password link for {target['email']}")
    return {"email": target["email"], "token": token, "expires_at": time.time() + PASSWORD_RESET_TTL_SECONDS}


def _user_for_reset(conn: sqlite3.Connection, token: str) -> sqlite3.Row:
    _require_local_mode()
    user = find_password_reset(conn, token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This link has expired or was already used. Ask an administrator for a new one.",
        )
    return user


@router.post("/password-reset/check")
def check_reset_link(payload: PasswordResetCheck, request: Request, conn: sqlite3.Connection = Depends(get_db)):
    """Say whose password a link is for, before they type a new one."""
    enforce_ip_rate_limit(conn, _client_ip(request), "reset_check", "RESET_CHECK_RATE_LIMIT_PER_5M", 20, window=300.0)
    return {"email": _user_for_reset(conn, payload.token)["email"]}


@router.post("/password-reset")
def reset_password(
    payload: PasswordResetRequest,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
):
    """Choose a new password with a one-time link, and sign in. Earlier sessions are signed out."""
    enforce_ip_rate_limit(conn, _client_ip(request), "reset_apply", "RESET_RATE_LIMIT_PER_5M", 10, window=300.0)
    user = _user_for_reset(conn, payload.token)
    _require_good_password(payload.password, user["email"], user["full_name"] or "")
    pw_hash = hash_password(payload.password)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE;")
    user = _user_for_reset(conn, payload.token)  # looked up again under the lock, so a link works only once
    set_password(conn, user["id"], pw_hash)
    conn.commit()
    _sign_in(request, response, conn, user["id"])
    principal = Principal(user_id=user["id"], email=user["email"], full_name=user["full_name"] or "", role=user["role"], provider="local")
    record_audit_event(conn, principal, "auth.password_reset", "user", str(user["id"]), "Chose a new password with a one-time link")
    return {"user": principal.to_dict()}


@router.get("/users", response_model=List[UserResponse])
def list_users(
    principal: Principal = Depends(require_roles("admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    rows = conn.execute(
        "SELECT id, email, full_name, role, provider, created_at FROM users ORDER BY id ASC;"
    ).fetchall()
    return [dict(r) for r in rows]


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreateRequest,
    principal: Principal = Depends(require_roles("admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    email = payload.email.strip().lower()
    if conn.execute("SELECT 1 FROM users WHERE lower(email) = ?;", (email,)).fetchone():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A user with that email already exists.")
    if payload.password:
        _require_good_password(payload.password, email, payload.full_name)
    pw_hash = hash_password(payload.password) if payload.password else ""
    cur = conn.execute(
        """
        INSERT INTO users (email, full_name, password_hash, role, provider)
        VALUES (?, ?, ?, ?, 'local');
        """,
        (email, payload.full_name.strip() or email, pw_hash, payload.role),
    )
    user_id = cur.lastrowid
    conn.commit()
    record_audit_event(conn, principal, "auth.user_create", "user", str(user_id), f"Created {email} ({payload.role})")
    row = conn.execute(
        "SELECT id, email, full_name, role, provider, created_at FROM users WHERE id = ?;",
        (user_id,),
    ).fetchone()
    return dict(row)


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_id: int,
    principal: Principal = Depends(require_roles("admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    # Nobody else can be removed between the check for the last administrator and the deletion.
    conn.commit()
    conn.execute("BEGIN IMMEDIATE;")
    target = conn.execute("SELECT id, email, role FROM users WHERE id = ?;", (user_id,)).fetchone()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if target["role"] == "admin":
        admin_count = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin';").fetchone()[0]
        if admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot delete the last administrator account.",
            )
    conn.execute("DELETE FROM users WHERE id = ?;", (user_id,))
    conn.commit()
    record_audit_event(conn, principal, "auth.user_delete", "user", str(user_id), f"Deleted {target['email']}")


@router.get("/audit-log", response_model=List[AuditLogEntry])
def get_audit_log(
    limit: int = 100,
    principal: Principal = Depends(require_roles("admin")),
    conn: sqlite3.Connection = Depends(get_db),
):
    safe_limit = max(1, min(int(limit), 500))
    rows = conn.execute(
        """
        SELECT id, actor_email, actor_role, action, target_type, target_id, summary, created_at
        FROM audit_log
        ORDER BY id DESC
        LIMIT ?;
        """,
        (safe_limit,),
    ).fetchall()
    return [dict(r) for r in rows]
