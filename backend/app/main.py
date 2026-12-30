"""FastAPI application entry point for the RFP Response Assistant."""

import ipaddress
import logging
import mimetypes
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse, urlsplit

logger = logging.getLogger(__name__)

mimetypes.add_type("font/woff2", ".woff2")  # missing from the slim container image

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.body_limit import BodyLimitMiddleware
from app.password_gate import PasswordGate
from app.database import init_db, get_db_connection
from app.schemas import HealthResponse
from app.services.auth import Principal, SESSION_COOKIE_NAME, get_auth_mode, get_current_principal
from app.api.settings import router as settings_router
from app.api.services import router as services_router
from app.api.rfps import router as rfps_router
from app.api.kb import router as kb_router
from app.api.pricing import router as pricing_router
from app.api.auth import router as auth_router
from app.api.rfp_extras import router as rfp_extras_router

APP_VERSION = "1.1.0"


_IS_PROD = os.environ.get("APP_ENV", os.environ.get("ENV", "")).strip().lower() == "production"
_DISABLE_DOCS = _IS_PROD or os.environ.get("DISABLE_DOCS", "").strip().lower() in ("1", "true", "yes")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialise the database (tables + seed defaults) on startup."""
    auth_mode = get_auth_mode()  # raises on a misspelt value, so the server never starts without its login
    if _IS_PROD and auth_mode == "disabled" and os.environ.get("ALLOW_UNAUTHENTICATED_PROD", "") != "1":
        raise RuntimeError(
            "Refusing to start in production with AUTH_MODE=disabled. "
            "Configure AUTH_MODE=local|clerk|auth0|okta (or set ALLOW_UNAUTHENTICATED_PROD=1 explicitly)."
        )
    if _IS_PROD:
        enc_key = os.environ.get("ENCRYPTION_KEY", "").strip()
        if not enc_key:
            logger.warning("ENCRYPTION_KEY is unset in production — secrets stored in SQLite are not encrypted at rest.")
        else:
            try:
                from cryptography.fernet import Fernet
                Fernet(enc_key.encode("utf-8"))
            except Exception as exc:
                raise RuntimeError(
                    "ENCRYPTION_KEY is not a valid 32-byte url-safe base64 Fernet key. "
                    "Generate one with: python3 -c \"import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())\""
                ) from exc
    init_db()
    yield


app = FastAPI(
    title="RFP Response Assistant API",
    description="Backend API supporting AI-assisted first-draft RFP response generation.",
    version=APP_VERSION,
    docs_url=None if _DISABLE_DOCS else "/docs",
    redoc_url=None if _DISABLE_DOCS else "/redoc",
    openapi_url=None if _DISABLE_DOCS else "/openapi.json",
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """Say what was wrong without repeating it: the value may be a password, or a number JSON can't carry."""
    problems = [{key: err[key] for key in ("type", "loc", "msg")} for err in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": problems})


@app.exception_handler(sqlite3.IntegrityError)
@app.exception_handler(OverflowError)
@app.exception_handler(UnicodeEncodeError)
async def unusable_value_handler(request: Request, exc: Exception):
    """A value the database can't hold is the sender's mistake, not a server failure."""
    logger.warning("%s %s refused: %s", request.method, request.scope["path"], exc)
    return JSONResponse(
        status_code=422,
        content={"detail": "A value is not allowed here, or refers to something that no longer exists."},
    )


def _allowed_origins() -> list:
    """Dev origins for the Vite server and common alternates; extend via CORS_ORIGINS env (comma-separated)."""
    ports = ("3010", "4010", "5173", "3000")
    origins = [f"http://{host}:{port}" for port in ports for host in ("localhost", "127.0.0.1")]
    extra = os.environ.get("CORS_ORIGINS", "")
    origins += [o.strip() for o in extra.split(",") if o.strip()]
    return origins


# Added first, so they run last: a refusal still gets the headers added below, and only a request
# that has fully arrived takes a place at the password gate.
app.add_middleware(PasswordGate)
app.add_middleware(BodyLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-LLM-Engine", "X-LLM-Model", "X-LLM-Fallback-From"],
)


def _request_self_origin(request: Request) -> str:
    """Return this request's own scheme://host origin (honouring X-Forwarded-Proto only when TRUST_PROXY=1)."""
    host = request.headers.get("host", "").strip()
    if not host:
        return ""
    trust_proxy = os.environ.get("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes")
    scheme = (
        request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if trust_proxy
        else ""
    ) or request.url.scheme
    if scheme not in ("http", "https"):
        return ""
    return f"{scheme}://{host}"


def _hostname(netloc: str) -> str:
    """Hostname from a Host header or origin netloc; '' when it is missing or malformed."""
    try:
        parsed = urlsplit(f"//{netloc.strip()}")
        if parsed.path or parsed.query or parsed.fragment or parsed.username is not None:
            return ""
        return (parsed.hostname or "").lower()
    except ValueError:
        return ""


def _ip_literal(host: str):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _is_loopback(host: str) -> bool:
    ip = _ip_literal(host)
    return ip.is_loopback if ip else host == "localhost" or host.endswith(".localhost")


def _open_mode_host_allowed(host: str) -> bool:
    """With AUTH_MODE=disabled, only answer to names a public website cannot point at this machine.

    DNS rebinding needs a public domain name, so IP addresses, localhost and single-label names
    (Docker services) are safe. Other names have to be listed in ALLOWED_HOSTS or CORS_ORIGINS.
    """
    if not host:
        return False
    if _ip_literal(host) or _is_loopback(host) or "." not in host:
        return True
    listed = {h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}
    return host in listed or host in {_hostname(urlsplit(o).netloc) for o in _allowed_origins()}


def _open_mode_origin_allowed(origin: str, host: str) -> bool:
    """With AUTH_MODE=disabled, only this app's own pages may send state-changing requests."""
    if origin in _allowed_origins():
        return True
    parsed = urlsplit(origin)
    origin_host = _hostname(parsed.netloc) if parsed.scheme in ("http", "https") else ""
    return bool(origin_host) and (origin_host == host or _is_loopback(origin_host))


def _resolve_static_dir() -> Optional[Path]:
    """Return built frontend dist directory when SERVE_FRONTEND=1 or STATIC_DIR is set."""
    explicit = os.environ.get("STATIC_DIR", "").strip()
    serve_flag = os.environ.get("SERVE_FRONTEND", "").strip().lower() in ("1", "true", "yes")
    if explicit:
        candidate = Path(explicit).resolve()
        return candidate if (candidate / "index.html").is_file() else None
    if serve_flag:
        for rel in (
            Path(__file__).resolve().parent.parent / "static",
            Path(__file__).resolve().parent.parent.parent / "frontend" / "dist",
        ):
            candidate = rel.resolve()
            if (candidate / "index.html").is_file():
                return candidate
    return None


@app.middleware("http")
async def security_headers_and_csrf_middleware(request: Request, call_next):
    auth_mode = get_auth_mode()
    # Without a login, the browser itself is the only thing keeping other websites out.
    if auth_mode == "disabled":
        host = _hostname(request.headers.get("host", ""))
        if not _IS_PROD and not _open_mode_host_allowed(host):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Unrecognised hostname. Add it to ALLOWED_HOSTS to use the app from this address."},
            )
        origin = request.headers.get("origin", "").strip()
        if origin and request.method not in ("GET", "HEAD", "OPTIONS") and not _open_mode_origin_allowed(origin, host):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Cross-origin state-changing request rejected."},
            )

    # CSRF Origin/Referer check on state-changing cookie-authenticated requests in local auth mode.
    if (
        auth_mode == "local"
        and request.method in ("POST", "PUT", "PATCH", "DELETE")
        and SESSION_COOKIE_NAME in request.cookies
    ):
        allowed = set(_allowed_origins())
        self_origin = _request_self_origin(request)
        if self_origin:
            allowed.add(self_origin)
        origin = request.headers.get("origin", "").strip()
        referer = request.headers.get("referer", "").strip()
        if origin:
            if origin not in allowed:
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Cross-origin state-changing request rejected."},
                )
        elif referer:
            rp = urlparse(referer)
            ref_origin = f"{rp.scheme}://{rp.netloc}" if rp.scheme and rp.netloc else ""
            if not ref_origin or ref_origin not in allowed:
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Cross-origin state-changing request rejected."},
                )
        elif _IS_PROD:
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Missing Origin/Referer header rejected in production."},
            )

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if _IS_PROD:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.scope["path"].startswith("/api/"):
        csp = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        # Bids and user details must not stay in the browser's disk cache after signing out.
        response.headers.setdefault("Cache-Control", "no-store")
    else:
        csp = (
            "default-src 'self'; img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; font-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
    response.headers.setdefault("Content-Security-Policy", csp)
    return response


import re as _re

_VIEWER_ALLOWED_WRITE_RE = _re.compile(
    r"^/api/rfps/\d+/(comments(/\d+)?|approval)$"
)


def _require_write_for_editors(
    request: Request,
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    """Enforce 4-tier RBAC on RFP/KB mutating methods:
    - viewer: read-only, EXCEPT can add/resolve review comments and submit approval feedback.
    - editor / brand_lead / admin: full write on RFPs & KB (KB edits/seeds allowed).
    """
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and principal.role == "viewer":
        # Use the path that was routed: request.url is rebuilt from the Host header, which the caller controls.
        if _VIEWER_ALLOWED_WRITE_RE.match(request.scope["path"]) and request.method in ("POST", "PATCH", "PUT"):
            return principal
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewer role can only add review comments and approval feedback.",
        )
    return principal


def _require_master_catalog_admin(
    request: Request,
    principal: Principal = Depends(get_current_principal),
) -> Principal:
    """Master pricing rate card and services taxonomy edits require admin or brand_lead."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and principal.role not in ("admin", "brand_lead"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators or brand/commercial leads can edit the master rate card or services taxonomy.",
        )
    return principal


_auth_dep = [Depends(get_current_principal)]
_editor_write_dep = [Depends(get_current_principal), Depends(_require_write_for_editors)]
_catalog_write_dep = [Depends(get_current_principal), Depends(_require_master_catalog_admin)]
app.include_router(settings_router, prefix="/api", dependencies=_auth_dep)
app.include_router(services_router, prefix="/api", dependencies=_catalog_write_dep)
app.include_router(rfps_router, prefix="/api", dependencies=_editor_write_dep)
app.include_router(rfp_extras_router, prefix="/api", dependencies=_editor_write_dep)
app.include_router(kb_router, prefix="/api", dependencies=_editor_write_dep)
app.include_router(pricing_router, prefix="/api", dependencies=_catalog_write_dep)
app.include_router(auth_router, prefix="/api")


@app.head("/api/health", include_in_schema=False)
@app.get("/api/health", response_model=HealthResponse, tags=["Health"])
def health_check():
    """Verify backend status and SQLite database connectivity without leaking internals."""
    try:
        conn = get_db_connection()
        conn.execute("SELECT 1;").fetchone()
        conn.close()
        return {"status": "ok", "version": APP_VERSION, "database": "connected"}
    except Exception:  # pragma: no cover - defensive
        logger.exception("Database health check failed")
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "error", "version": APP_VERSION, "database": "unavailable"},
        )


# Optional single-container SPA hosting (enabled via SERVE_FRONTEND=1 or STATIC_DIR=/path/to/dist).
_STATIC_DIR = _resolve_static_dir()
if _STATIC_DIR is not None:
    _RESERVED_PREFIXES = ("api/", "docs", "redoc", "openapi.json")

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def serve_spa(full_path: str = ""):
        clean = full_path.lstrip("/")
        if clean == "api" or any(clean == p.rstrip("/") or clean.startswith(p) for p in _RESERVED_PREFIXES):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
        # Never expose dotfiles or traverse outside _STATIC_DIR
        if clean and "\0" not in clean and not any(part.startswith(".") for part in Path(clean).parts):
            candidate = (_STATIC_DIR / clean).resolve()
            try:
                within = candidate.is_relative_to(_STATIC_DIR)
            except AttributeError:  # pragma: no cover - Python <3.9 guard
                within = str(candidate).startswith(str(_STATIC_DIR) + os.sep)
            if within and os.path.isfile(candidate):  # unlike Path.is_file, False for a name that is too long
                headers = (
                    {"Cache-Control": "public, max-age=31536000, immutable"}
                    if clean.startswith("assets/")
                    else {"Cache-Control": "no-cache"}
                )
                return FileResponse(candidate, headers=headers)
        # Missing asset file should 404 rather than return HTML with wrong MIME type
        if clean.startswith("assets/"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
        return FileResponse(_STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
