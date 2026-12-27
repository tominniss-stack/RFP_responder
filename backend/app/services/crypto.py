"""At-rest encryption helper for stored API secrets.

When ENCRYPTION_KEY is set (a URL-safe base64 Fernet key generated via
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`),
secrets saved in SQLite are encrypted with Fernet (AES-128-CBC + HMAC-SHA256) and
tagged with the `enc:v1:` prefix.

When ENCRYPTION_KEY is unset, values pass through unchanged so single-user local
development remains frictionless. Existing plaintext values remain readable even
after enabling ENCRYPTION_KEY until they are re-saved.
"""

import os
from typing import Optional

ENC_PREFIX = "enc:v1:"


def encryption_enabled() -> bool:
    return bool(os.environ.get("ENCRYPTION_KEY", "").strip())


def _get_fernet():
    key = os.environ.get("ENCRYPTION_KEY", "").strip()
    if not key:
        return None
    from cryptography.fernet import Fernet
    return Fernet(key.encode("utf-8"))


def encrypt_secret(value: Optional[str]) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    if raw.startswith(ENC_PREFIX):
        return raw
    fernet = _get_fernet()
    if not fernet:
        return raw
    token = fernet.encrypt(raw.encode("utf-8")).decode("utf-8")
    return f"{ENC_PREFIX}{token}"


def decrypt_secret(value: Optional[str]) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    if not raw.startswith(ENC_PREFIX):
        return raw
    fernet = _get_fernet()
    if not fernet:
        raise RuntimeError(
            "Database contains an encrypted secret (enc:v1:), but ENCRYPTION_KEY is not set."
        )
    from cryptography.fernet import InvalidToken
    token = raw[len(ENC_PREFIX):].encode("utf-8")
    try:
        return fernet.decrypt(token).decode("utf-8")
    except InvalidToken as exc:
        raise RuntimeError("Failed to decrypt stored secret: ENCRYPTION_KEY does not match.") from exc
