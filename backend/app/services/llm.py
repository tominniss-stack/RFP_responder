"""Multi-provider LLM client and RFP section classification engine.

Supports:
1. Anthropic Claude (/v1/messages)
2. Google Gemini (/v1beta/models/{model}:generateContent)
3. Groq (/openai/v1/chat/completions)
4. Local / OpenAI-compatible endpoints (Ollama, LM Studio, vLLM, etc.)
5. A deterministic keyword-matching mock engine for offline use and tests.

Engine selection is explicit and never silent: when a live provider is configured
and fails, the error is raised as `LLMProviderError` so callers can surface it
rather than quietly substituting mock output. The engine actually used is always
reported alongside the result via `call_model_with_meta()`.
"""

import json
import ipaddress
import os
import re
import socket
import sqlite3
from typing import Any, Dict, List, Literal, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request

from app.database import get_db_connection
from app.models import AGENCY_NAME, DEFAULT_CLASSIFICATION_MODEL, DEFAULT_GENERATION_MODEL


class LLMProviderError(RuntimeError):
    """Raised when a configured live provider call fails."""

    def __init__(self, provider: str, model: str, detail: str):
        self.provider = provider
        self.model = model
        self.detail = detail
        super().__init__(f"{provider} ({model}) request failed: {detail}")


MOCK_MODEL_NAME = "mock-deterministic"

CLASSIFICATION_SYSTEM_PROMPT = """You are analysing a Request for Proposal (RFP) document that has been split into
its constituent sections/questions. For each section, classify it into exactly
one of the following categories:

- BOILERPLATE: Can be answered using standard company information (who we are,
  team bios, certifications, insurance, past case studies, general methodology).
- PRICING: Requires cost/rate/budget figures.
- STRATEGIC_DECISION: Requires a judgment call about approach, technology, or
  methodology that isn't a fixed company fact — e.g. choice of platform,
  build vs. buy, staffing model, timeline trade-offs. This is NOT something
  that can be answered from past documents alone, because the "right" answer
  depends on this specific project.
- GAP: Requires specific factual/experience information that may not exist in
  our knowledge base (e.g. "describe your experience in [niche sector]").
- COMPLIANCE_ADMIN: Formalities — signatures, declarations, submission checklists.

For each section, also:
1. Extract the exact question/requirement text as written.
2. If STRATEGIC_DECISION, draft ONE short, specific question we should ask our
   internal team to resolve it, and suggest a default answer if a similar
   decision appears in past proposals provided in context.
3. Rate confidence (high/medium/low) in your classification.

Output valid JSON only, in this schema:
[
  {
    "section_id": "",
    "heading": "",
    "original_text": "",
    "classification": "",
    "confidence": "",
    "clarifying_question": "",
    "suggested_default": ""
  }
]"""


def mock_classify_sections(sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deterministic keyword-matching classifier mirroring the LLM output schema."""
    results = []

    for idx, s in enumerate(sections, start=1):
        sec_id = s.get("id") or s.get("section_id") or idx
        heading = s.get("heading", f"Section {idx}")
        orig_text = s.get("original_text", "")
        htext = f"{heading} {orig_text}".lower()

        # 1. Ambiguous Section Edge Case (blending strategy approach + experience gap)
        if "accessibility" in htext or ("wcag" in htext and "experience" in htext):
            cat = "strategic_decision"
            conf = "medium"
            cq = "What specific WCAG conformance level (AA vs AAA) and automated testing suite is required?"
            sd = "Propose WCAG 2.2 AA standard compliance with axe DevTools automated scans."

        # 2. Pricing
        elif any(
            bool(re.search(r"\brates?\b", htext)) if k == "rate" else (k in htext)
            for k in ["price", "pricing", "day rate", "hourly rate", "rate", "cost", "budget", "fee", "commercial", "quote", "financial"]
        ):
            cat = "pricing"
            conf = "high"
            cq = ""
            sd = ""

        # 3. Strategic Decision
        elif any(k in htext for k in ["cms", "platform", "build vs buy", "build vs. buy", "technical approach", "architecture", "stack", "recommendation", "strategy", "trade-off", "decoupled", "headless"]):
            cat = "strategic_decision"
            conf = "high"
            cq = f"Which CMS and front-end rendering approach should we propose for {heading}?"
            sd = "Recommend a headless CMS with a statically rendered front end for speed and compliance."

        # 4. Information Gap
        elif any(k in htext for k in ["public health", "nhs", "telemetry", "experience in", "case study in", "case studies in", "past experience with", "track record in", "niche", "specialist"]):
            cat = "gap"
            conf = "low" if ("public health" in htext or "nhs" in htext) else "medium"
            cq = f"Do we have verified case studies or credentials for: {heading}?"
            sd = "Highlight data compliance frameworks and consult relevant team lead for past sector work."

        # 5. Compliance / Admin
        elif any(k in htext for k in ["declaration", "sign-off", "signature", "compliance", "sign", "terms and conditions", "terms", "nda", "checklist", "gdpr", "data protection"]):
            cat = "compliance_admin"
            conf = "high"
            cq = ""
            sd = ""

        # 6. Boilerplate (Default)
        else:
            cat = "boilerplate"
            conf = "high"
            cq = ""
            sd = ""

        results.append({
            "section_id": sec_id,
            "heading": heading,
            "original_text": orig_text,
            "classification": cat,
            "confidence": conf,
            "clarifying_question": cq,
            "suggested_default": sd,
        })

    return results


def call_claude_api(api_key: str, model: str, prompt: str, system_prompt: Optional[str] = None) -> str:
    """Dispatches prompt to Anthropic Claude Messages API."""
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload: Dict[str, Any] = {
        "model": model,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system_prompt:
        payload["system"] = system_prompt

    data_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")

    try:
        with _SAFE_OPENER.open(req, timeout=90.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500] if hasattr(exc, "read") else str(exc)
        raise LLMProviderError("Claude", model, f"HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMProviderError("Claude", model, str(exc)) from exc
    except ValueError as exc:
        raise LLMProviderError("Claude", model, f"invalid JSON response: {exc}") from exc

    content = body.get("content", [])
    if content and isinstance(content, list) and "text" in content[0]:
        return content[0]["text"]
    raise LLMProviderError("Claude", model, "response contained no text content")


def call_gemini_api(api_key: str, model: str, prompt: str, system_prompt: Optional[str] = None) -> str:
    """Dispatches prompt to Google Gemini generateContent API."""
    clean_model = (model or "").replace("models/", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._:-]+", clean_model):
        raise LLMProviderError("Gemini", model, "invalid Gemini model identifier")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent"
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}

    contents = [{"parts": [{"text": prompt}]}]
    payload: Dict[str, Any] = {
        "contents": contents,
    }
    if system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    data_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")

    try:
        with _SAFE_OPENER.open(req, timeout=90.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500] if hasattr(exc, "read") else str(exc)
        raise LLMProviderError("Gemini", model, f"HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMProviderError("Gemini", model, str(exc)) from exc
    except ValueError as exc:
        raise LLMProviderError("Gemini", model, f"invalid JSON response: {exc}") from exc

    candidates = body.get("candidates", [])
    if candidates and "content" in candidates[0]:
        parts = candidates[0]["content"].get("parts", [])
        if parts and "text" in parts[0]:
            return parts[0]["text"]
    raise LLMProviderError("Gemini", model, "response contained no text content")


GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_LOCAL_BASE_URL = "http://127.0.0.1:11434/v1"

_BLOCKED_METADATA_HOSTS = {"metadata.google.internal", "metadata.goog", "instance-data"}
_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")
_AWS_IPV6_IMDS_NET = ipaddress.IPv6Network("fd00:ec2::/112")
_OBFUSCATED_IPV4_RE = re.compile(r"^(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+)){0,3}$", re.IGNORECASE)


def _is_canonical_ipv4(host: str) -> bool:
    try:
        return str(ipaddress.IPv4Address(host)) == host
    except ValueError:
        return False


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block HTTP redirects on outbound LLM/discovery requests to prevent SSRF bypasses."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"Redirect blocked ({code})", headers, fp)


_SAFE_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def validate_outbound_url(base_url: str, *, allow_loopback: bool = True) -> str:
    """Validate an outbound LLM/CRM/OIDC endpoint URL against SSRF vectors.

    - Requires https:// when allow_loopback=False (never send Bearer/API keys over plaintext HTTP).
    - Rejects embedded URL userinfo (user:pass@host).
    - Strips trailing FQDN dots before checking cloud metadata hostnames.
    - Blocks link-local, unspecified, multicast, reserved, and AWS IPv6 IMDS (fd00:ec2::/112) always.
    - Rejects non-canonical numeric IPv4 literals (including inside ::ffff:...).
    - Loopback/private/CGNAT is allowed only for explicit local-model servers (allow_loopback=True).
    """
    cleaned = (base_url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(cleaned)
    allowed_schemes = ("http", "https") if allow_loopback else ("https",)
    if parsed.scheme not in allowed_schemes or not parsed.hostname:
        req_msg = "http:// or https://" if allow_loopback else "https://"
        raise ValueError(f"Base URL must use {req_msg} and include a valid hostname.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Embedded credentials in outbound URL are not allowed.")

    host = parsed.hostname.lower().strip("[]").rstrip(".")
    if not host:
        raise ValueError("Outbound URL hostname is invalid.")
    if host in _BLOCKED_METADATA_HOSTS:
        raise ValueError(f"Blocked metadata hostname: {host}")

    # Reject octal/hex/decimal/shorthand numeric IPv4 bypasses (both standalone and inside ::ffff:...)
    if _OBFUSCATED_IPV4_RE.fullmatch(host) and not _is_canonical_ipv4(host):
        raise ValueError(f"Non-canonical numeric IP hostname is not allowed: {host}")
    if host.startswith("::ffff:") and "." in host:
        mapped_tail = host.split("::ffff:", 1)[1]
        if not _is_canonical_ipv4(mapped_tail):
            raise ValueError(f"Non-canonical IPv4-mapped IPv6 hostname is not allowed: {host}")

    # Direct IP literal check
    try:
        ip = ipaddress.ip_address(host)
        ips = [ip]
    except ValueError:
        ips = []
        try:
            for info in socket.getaddrinfo(host, None):
                addr = info[4][0]
                try:
                    ips.append(ipaddress.ip_address(addr))
                except ValueError:
                    continue
        except socket.gaierror:
            pass

    for raw_ip in ips:
        ip = raw_ip.ipv4_mapped if isinstance(raw_ip, ipaddress.IPv6Address) and raw_ip.ipv4_mapped else raw_ip
        if (
            ip.is_link_local
            or ip.is_unspecified
            or ip.is_multicast
            or ip.is_reserved
            or (isinstance(ip, ipaddress.IPv6Address) and ip in _AWS_IPV6_IMDS_NET)
        ):
            raise ValueError(f"Outbound target IP is not allowed: {raw_ip}")
        if not allow_loopback and (
            ip.is_loopback
            or ip.is_private
            or (isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET)
        ):
            raise ValueError(f"Private/loopback/CGNAT target IP is not allowed: {raw_ip}")

    return cleaned


def call_openai_compatible_api(
    base_url: str,
    model: str,
    prompt: str,
    system_prompt: Optional[str] = None,
    api_key: str = "",
    provider_label: str = "OpenAI-compatible",
) -> str:
    """Dispatches prompt to an OpenAI-compatible /chat/completions endpoint (Groq, Ollama, LM Studio, vLLM)."""
    is_groq = provider_label.lower() == "groq"
    try:
        clean_base = validate_outbound_url(base_url or DEFAULT_LOCAL_BASE_URL, allow_loopback=not is_groq)
    except ValueError as exc:
        raise LLMProviderError(provider_label, model, f"Unsafe endpoint URL: {exc}") from exc
    url = f"{clean_base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key and api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    messages: List[Dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
    }

    data_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")

    try:
        with _SAFE_OPENER.open(req, timeout=60.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500] if hasattr(exc, "read") else str(exc)
        raise LLMProviderError(provider_label, model, f"HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMProviderError(provider_label, model, str(exc)) from exc
    except ValueError as exc:
        raise LLMProviderError(provider_label, model, f"invalid JSON response: {exc}") from exc

    choices = body.get("choices", [])
    if choices and isinstance(choices, list):
        msg = choices[0].get("message", {})
        if isinstance(msg, dict) and msg.get("content"):
            return str(msg["content"])
    raise LLMProviderError(provider_label, model, "response contained no message content")


def list_provider_models(
    provider: str,
    api_key: str = "",
    base_url: str = "",
) -> Tuple[List[Dict[str, str]], str, Optional[str]]:
    """Fetch available models directly from the selected provider's API.

    Returns (models, source, error) where models is a list of {'id': ..., 'label': ...}.
    """
    prov = (provider or "").strip().lower()
    key = (api_key or "").strip()

    if prov == "mock":
        return [{"id": MOCK_MODEL_NAME, "label": "Mock deterministic (offline)"}], "live", None

    try:
        if prov == "gemini":
            if not key:
                return [], "missing_key", "Enter and save a Gemini API key to load available models."
            url = "https://generativelanguage.googleapis.com/v1beta/models"
            req = urllib.request.Request(
                url,
                headers={"Accept": "application/json", "x-goog-api-key": key},
                method="GET",
            )
            with _SAFE_OPENER.open(req, timeout=15.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            models: List[Dict[str, str]] = []
            for item in body.get("models", []):
                methods = item.get("supportedGenerationMethods", [])
                if methods and "generateContent" not in methods:
                    continue
                raw_name = str(item.get("name", ""))
                model_id = raw_name.replace("models/", "").strip()
                if not model_id:
                    continue
                display = str(item.get("displayName", "")).strip()
                label = f"{display} ({model_id})" if display and display != model_id else model_id
                models.append({"id": model_id, "label": label})
            # Bubble gemini-flash-latest & latest flash models to the top
            models.sort(key=lambda m: (0 if m["id"] == "gemini-flash-latest" else (1 if "flash" in m["id"] else 2), m["id"]))
            return models, "live", None

        if prov == "claude":
            if not key:
                return [], "missing_key", "Enter and save an Anthropic API key to load available models."
            url = "https://api.anthropic.com/v1/models"
            req = urllib.request.Request(
                url,
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "Accept": "application/json",
                },
                method="GET",
            )
            with _SAFE_OPENER.open(req, timeout=15.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            models = []
            for item in body.get("data", []):
                model_id = str(item.get("id", "")).strip()
                if not model_id:
                    continue
                display = str(item.get("display_name", "")).strip()
                label = f"{display} ({model_id})" if display and display != model_id else model_id
                models.append({"id": model_id, "label": label})
            return models, "live", None

        if prov == "groq":
            if not key:
                return [], "missing_key", "Enter and save a Groq API key to load available models."
            url = f"{GROQ_BASE_URL}/models"
            req = urllib.request.Request(
                url,
                headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
                method="GET",
            )
            with _SAFE_OPENER.open(req, timeout=15.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            models = []
            for item in body.get("data", []):
                model_id = str(item.get("id", "")).strip()
                if not model_id:
                    continue
                owner = str(item.get("owned_by", "")).strip()
                label = f"{model_id} ({owner})" if owner else model_id
                models.append({"id": model_id, "label": label})
            models.sort(key=lambda m: m["id"])
            return models, "live", None

        if prov == "local":
            try:
                clean_base = validate_outbound_url(base_url or DEFAULT_LOCAL_BASE_URL, allow_loopback=True)
            except ValueError as exc:
                return [], "error", f"Unsafe local base URL: {exc}"
            url = f"{clean_base}/models"
            headers = {"Accept": "application/json"}
            if key:
                headers["Authorization"] = f"Bearer {key}"
            req = urllib.request.Request(url, headers=headers, method="GET")
            with _SAFE_OPENER.open(req, timeout=5.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            models = []
            for item in body.get("data", []):
                model_id = str(item.get("id", "")).strip()
                if not model_id:
                    continue
                models.append({"id": model_id, "label": model_id})
            models.sort(key=lambda m: m["id"])
            return models, "live", None

        return [], "error", f"Unsupported provider: {provider}"

    except urllib.error.HTTPError as exc:
        return [], "error", f"{prov} returned HTTP {exc.code}."
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if prov == "local":
            return [], "error", f"Could not reach local model server at {base_url or DEFAULT_LOCAL_BASE_URL}: {exc}"
        return [], "error", f"Network error loading {prov} models: {exc}"
    except ValueError as exc:
        return [], "error", f"Invalid JSON from {prov} models endpoint: {exc}"


def get_current_settings(conn: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    """Retrieve settings record from database."""
    close_after = False
    if conn is None:
        conn = get_db_connection()
        close_after = True

    try:
        cur = conn.execute("SELECT * FROM settings WHERE id = 1;")
        row = cur.fetchone()
        data = dict(row) if row else {}
        from app.services.crypto import decrypt_secret
        for col in ("claude_api_key", "gemini_api_key", "groq_api_key", "local_api_key", "hubspot_api_key"):
            if data.get(col):
                data[col] = decrypt_secret(data[col])

        # Environment-managed integration overrides (ops/admin .env takes precedence over DB)
        env_overrides = {
            "claude_api_key": ("CLAUDE_API_KEY", "ANTHROPIC_API_KEY"),
            "gemini_api_key": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
            "groq_api_key": ("GROQ_API_KEY",),
            "local_base_url": ("LOCAL_BASE_URL",),
            "local_api_key": ("LOCAL_API_KEY",),
            "hubspot_api_key": ("HUBSPOT_API_KEY",),
            "hubspot_portal_id": ("HUBSPOT_PORTAL_ID",),
        }
        for col, env_names in env_overrides.items():
            for env_name in env_names:
                val = os.environ.get(env_name, "").strip()
                if val:
                    data[col] = val
                    break
        return data
    finally:
        if close_after:
            conn.close()


def resolve_engine(
    task_type: Literal["classification", "generation"],
    conn: Optional[sqlite3.Connection] = None,
) -> Tuple[str, str, str]:
    """Decide which engine will serve a task.

    Returns (engine, model, api_key) where engine is one of:
      'mock' | 'claude' | 'gemini' | 'groq' | 'local'
    The mock engine is chosen when:
      - MOCK_LLM=1 or TEST_MODE=1 is set in the environment, or
      - the configured provider/model is explicitly mock, or
      - no API key is configured for the selected cloud provider.
    """
    if os.environ.get("MOCK_LLM") == "1" or os.environ.get("TEST_MODE") == "1":
        return "mock", MOCK_MODEL_NAME, ""

    settings = get_current_settings(conn)
    default_model = DEFAULT_CLASSIFICATION_MODEL if task_type == "classification" else DEFAULT_GENERATION_MODEL
    model_key = "classification_model" if task_type == "classification" else "generation_model"
    prov_key = "classification_provider" if task_type == "classification" else "generation_provider"

    provider = (settings.get(prov_key) or "auto").strip().lower()
    model = (settings.get(model_key) or default_model).strip()
    lowered = model.lower()

    if provider == "mock" or lowered == MOCK_MODEL_NAME or lowered.startswith("mock"):
        return "mock", MOCK_MODEL_NAME, ""

    claude_key = (settings.get("claude_api_key") or "").strip()
    gemini_key = (settings.get("gemini_api_key") or "").strip()
    groq_key = (settings.get("groq_api_key") or "").strip()
    local_key = (settings.get("local_api_key") or "").strip()

    if provider == "claude":
        return ("claude", model, claude_key) if claude_key else ("mock", MOCK_MODEL_NAME, "")
    if provider == "gemini":
        return ("gemini", model, gemini_key) if gemini_key else ("mock", MOCK_MODEL_NAME, "")
    if provider == "groq":
        return ("groq", model, groq_key) if groq_key else ("mock", MOCK_MODEL_NAME, "")
    if provider == "local":
        return "local", model, local_key

    # 'auto' legacy fallback: infer provider from model name
    if "claude" in lowered and claude_key:
        return "claude", model, claude_key
    if ("gemini" in lowered or "google" in lowered) and gemini_key:
        return "gemini", model, gemini_key
    if any(tok in lowered for tok in ("groq", "llama", "mixtral")) and groq_key:
        return "groq", model, groq_key
    return "mock", MOCK_MODEL_NAME, ""


def call_model_with_meta(
    task_type: Literal["classification", "generation"],
    prompt: str,
    system_prompt: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> Tuple[str, Dict[str, str]]:
    """Dispatch a prompt and return (text, {"engine": ..., "model": ...}).

    Raises LLMProviderError when a live provider is configured but the call fails.
    There is deliberately no silent fallback to mock output in that case.
    """
    engine, model, api_key = resolve_engine(task_type, conn)
    meta = {"engine": engine, "model": model}

    if engine == "claude":
        return call_claude_api(api_key, model, prompt, system_prompt), meta
    if engine == "gemini":
        return call_gemini_api(api_key, model, prompt, system_prompt), meta
    if engine == "groq":
        return (
            call_openai_compatible_api(
                base_url=GROQ_BASE_URL,
                model=model,
                prompt=prompt,
                system_prompt=system_prompt,
                api_key=api_key,
                provider_label="Groq",
            ),
            meta,
        )
    if engine == "local":
        settings = get_current_settings(conn)
        base_url = (settings.get("local_base_url") or DEFAULT_LOCAL_BASE_URL).strip()
        return (
            call_openai_compatible_api(
                base_url=base_url,
                model=model,
                prompt=prompt,
                system_prompt=system_prompt,
                api_key=api_key,
                provider_label="Local",
            ),
            meta,
        )
    return _mock_dispatch(task_type, prompt, system_prompt=system_prompt), meta


def call_model(
    task_type: Literal["classification", "generation"],
    prompt: str,
    system_prompt: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> str:
    """Single entry point for all LLM calls (text only). See call_model_with_meta()."""
    text, _ = call_model_with_meta(task_type, prompt, system_prompt=system_prompt, conn=conn)
    return text


def _mock_dispatch(
    task_type: str,
    prompt: str,
    system_prompt: Optional[str] = None,
) -> str:
    """Deterministic fallback dispatcher returning compliant strings adhering to Master System Prompt."""
    if task_type == "classification":
        try:
            parsed_sections = json.loads(prompt)
            if isinstance(parsed_sections, list):
                classified = mock_classify_sections(parsed_sections)
                return json.dumps(classified, indent=2)
        except Exception:
            pass
        return json.dumps(mock_classify_sections([{"heading": "Section 1", "original_text": prompt}]))

    # Generation task adhering to the master system prompt rules
    draft_paragraphs: List[str] = []

    # Tone of voice check (e.g. tone prompt instructions propagated dynamically from settings)
    if system_prompt and "executive summary" in system_prompt.lower():
        draft_paragraphs.append(f"Executive Summary: {AGENCY_NAME} delivers verified excellence tailored to this requirement.")

    def _extract_section(header: str) -> Optional[str]:
        pattern = rf"(?:^|\n){re.escape(header)}\n(.*?)(?=\n[A-Z0-9 _-]+:|\Z)"
        m = re.search(pattern, prompt, re.DOTALL)
        return m.group(1).strip() if m else None

    sec_block = _extract_section("RFP SECTION TO DRAFT:")
    heading = "this requirement"
    req_text = ""
    classification = "boilerplate"
    if sec_block:
        hm = re.search(r"Heading:\s*(.+)", sec_block)
        if hm:
            heading = hm.group(1).strip()
        rm = re.search(r"Requirement:\s*(.+)", sec_block)
        if rm:
            req_text = rm.group(1).strip()
        cm = re.search(r"Classification:\s*([A-Z_]+)", sec_block)
        if cm:
            classification = cm.group(1).strip().lower()

    rag_block = _extract_section("RETRIEVED REFERENCE MATERIAL (RAG):")
    pricing_block = _extract_section("STRUCTURED PRICING DATA:")
    boilerplate_block = _extract_section("BOILERPLATE COMPANY INFORMATION:")
    notes_block = _extract_section("ACCOUNT MANAGER NOTES & RESOLUTIONS:")

    # 1. Pricing block handling (Rule 2: exact numbers, zero hallucination)
    if pricing_block:
        if "[MORE INFO REQUIRED:" in pricing_block:
            draft_paragraphs.append("[MORE INFO REQUIRED: Missing pricing data for requested services]")
        else:
            draft_paragraphs.append(pricing_block)

    # 2. Boilerplate block handling (Rule 1 & Rule 3)
    if boilerplate_block:
        if "[MORE INFO REQUIRED:" in boilerplate_block:
            draft_paragraphs.append("[MORE INFO REQUIRED: Company background and boilerplate not found in knowledge base]")
        else:
            draft_paragraphs.append(boilerplate_block)

    # 3. RAG reference material handling (Rule 1 & Rule 3)
    if rag_block:
        has_resolution = notes_block and ("Resolved Open Question" in notes_block or "resolution" in notes_block.lower())
        if "[MORE INFO REQUIRED:" in rag_block and not has_resolution:
            draft_paragraphs.append(
                f"We acknowledge the requirement for {heading}: {req_text}. "
                f"[MORE INFO REQUIRED: Describe specific past experience and evidence for {heading}]"
            )
        elif "[MORE INFO REQUIRED:" not in rag_block:
            draft_paragraphs.append(
                f"Our technical methodology for {heading} addresses the requirement ({req_text}): {rag_block}"
            )

    # 4. Account Manager Notes and Open Question Resolutions handling (Rule 1 & Rule 3)
    if notes_block:
        for line in notes_block.splitlines():
            line = line.strip()
            if not line:
                continue
            if "Resolved Open Question" in line:
                m_res = re.match(r"Resolved Open Question\s*#?\d*:\s*(.+)", line, re.IGNORECASE)
                res_val = m_res.group(1).strip() if m_res else line
                draft_paragraphs.append(f"Regarding {heading}: {res_val}")
            elif re.match(r"^Section Note(?:\s*#\d+)?:", line, re.IGNORECASE):
                m_sn = re.match(r"^Section Note(?:\s*#\d+)?:\s*(.+)", line, re.IGNORECASE)
                val = m_sn.group(1).strip() if m_sn else line
                if classification == "pricing":
                    draft_paragraphs.append(f"Commercial terms note: {val}")
                elif classification == "boilerplate":
                    draft_paragraphs.append(f"Delivery instruction: {val}")
                elif classification == "gap":
                    draft_paragraphs.append(f"Special requirement note: {val}")
                else:
                    draft_paragraphs.append(f"Tailored delivery instruction: {val}")
            elif re.match(r"^(?:Account Manager )?Whole-RFP Note(?:\s*#\d+)?:", line, re.IGNORECASE):
                m_wn = re.match(r"^(?:Account Manager )?Whole-RFP Note(?:\s*#\d+)?:\s*(.+)", line, re.IGNORECASE)
                val = m_wn.group(1).strip() if m_wn else line
                if classification == "pricing":
                    draft_paragraphs.append(f"Commercial context: {val}")
                elif classification == "boilerplate":
                    draft_paragraphs.append(f"Company context: {val}")
                elif classification == "gap":
                    draft_paragraphs.append(f"Context note: {val}")
                else:
                    draft_paragraphs.append(f"Strategic context: {val}")
            else:
                draft_paragraphs.append(line)

    # 5. Fallback if no specific blocks were extracted (e.g. arbitrary prompt)
    if not draft_paragraphs or (len(draft_paragraphs) == 1 and draft_paragraphs[0].startswith("Executive Summary:")):
        if "[MORE INFO REQUIRED:" in prompt:
            m_gap = re.search(r"\[MORE INFO REQUIRED:[^\]]+\]", prompt)
            gap_marker = m_gap.group(0) if m_gap else "[MORE INFO REQUIRED: Additional project information required]"
            draft_paragraphs.append(f"We understand the requirement for this section. {gap_marker}")
        else:
            draft_paragraphs.append("Draft response generated based on reference material and agency guidelines.")

    return "\n\n".join(draft_paragraphs)


def clean_json_response(raw_response: str) -> List[Dict[str, Any]]:
    """Extract and parse JSON array from model output, stripping Markdown code fences."""
    cleaned = raw_response.strip()
    # Strip ```json ... ``` or ``` ... ```
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    cleaned = cleaned.strip()

    # Locate array brackets if surrounding text exists
    first_bracket = cleaned.find("[")
    last_bracket = cleaned.rfind("]")
    if first_bracket != -1 and last_bracket != -1 and last_bracket > first_bracket:
        cleaned = cleaned[first_bracket:last_bracket + 1]

    parsed = json.loads(cleaned)
    if not isinstance(parsed, list):
        raise ValueError("Classification response must be a JSON array")
    return parsed


def classify_rfp_sections_with_meta(
    sections: List[Dict[str, Any]],
    conn: Optional[sqlite3.Connection] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Classify RFP sections and report which engine produced the result.

    Live provider failures propagate as LLMProviderError. A malformed-but-successful
    provider response (unparseable JSON) falls back to the deterministic classifier
    and is reported as engine='mock' with the attempted model recorded under 'fallback_from'.
    """
    if not sections:
        return [], {"engine": "mock", "model": MOCK_MODEL_NAME}

    # Prepare minimal representation for LLM prompt
    minimal_sections = [
        {
            "section_id": s.get("id") or s.get("section_id") or idx + 1,
            "heading": s.get("heading", f"Section {idx + 1}"),
            "original_text": s.get("original_text", ""),
        }
        for idx, s in enumerate(sections)
    ]

    prompt_json = json.dumps(minimal_sections, indent=2)

    raw_output, meta = call_model_with_meta(
        task_type="classification",
        prompt=prompt_json,
        system_prompt=CLASSIFICATION_SYSTEM_PROMPT,
        conn=conn,
    )

    try:
        parsed_results = clean_json_response(raw_output)

        # Normalize outputs to conform to SQLite constraints
        normalized = []
        for item in parsed_results:
            raw_cat = str(item.get("classification", "boilerplate")).lower().strip().replace(" ", "_")
            if raw_cat not in ["boilerplate", "pricing", "strategic_decision", "strategic", "gap", "compliance_admin"]:
                raw_cat = "boilerplate"
            raw_conf = str(item.get("confidence", "high")).lower().strip()
            if raw_conf not in ["high", "medium", "low"]:
                raw_conf = "high"

            normalized.append({
                "section_id": item.get("section_id"),
                "heading": item.get("heading", ""),
                "original_text": item.get("original_text", ""),
                "classification": raw_cat,
                "confidence": raw_conf,
                "clarifying_question": item.get("clarifying_question") or None,
                "suggested_default": item.get("suggested_default") or None,
            })
        return normalized, meta

    except (ValueError, json.JSONDecodeError, AttributeError, TypeError):
        # Provider answered but not with the required JSON schema — degrade visibly.
        fallback_meta = {"engine": "mock", "model": MOCK_MODEL_NAME, "fallback_from": meta.get("model", "")}
        return mock_classify_sections(minimal_sections), fallback_meta


def classify_rfp_sections(
    sections: List[Dict[str, Any]],
    conn: Optional[sqlite3.Connection] = None,
) -> List[Dict[str, Any]]:
    """Classify RFP sections (results only). See classify_rfp_sections_with_meta()."""
    results, _ = classify_rfp_sections_with_meta(sections, conn=conn)
    return results
