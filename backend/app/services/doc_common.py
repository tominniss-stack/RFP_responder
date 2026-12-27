"""Shared helpers for branded PDF and Word (.docx) proposal exports.

Keeps heading deduplication, template token interpolation, legal footer lines,
and header/footer image handling consistent across export formats.
"""

import base64
import io
import re
from typing import Any, Dict, Optional, Tuple


# Matches top-level numbering like "1. ", "1.0 ", "2) ", "Section 3: ", "04 - "
# Excludes 4-digit years like "2026 Strategy" and decimal sub-numbers like "2.1 Hosting".
_SECTION_WORD_RE = re.compile(r"^\s*section\s+\d+(?:\.0)?\s*[:.\-\)]\s*(.+)$", re.IGNORECASE)
_TOP_NUM_RE = re.compile(r"^\s*(\d{1,3})(?:\.0\.?\s+|[:.\)\-]\s+)(.+)$")
_SUB_NUM_RE = re.compile(r"^\s*\d{1,3}\.\d+(?:\.\d+)*\s*[:.\)\-\s]+\S")


def format_section_heading(idx: int, raw_heading: str) -> Tuple[Optional[str], str]:
    """Return (auto_number_or_None, clean_heading_text) without duplicating existing numbering.

    Examples:
      ("1. Agency Overview")         -> ("01", "Agency Overview")
      ("2.0 Headless CMS")           -> ("02", "Headless CMS")
      ("Section 3: Pricing")         -> ("03", "Pricing")
      ("2.1 Hosting & SLA")          -> (None, "2.1 Hosting & SLA")
      ("2026 Growth Plan")           -> ("01", "2026 Growth Plan")
      ("Executive Summary")          -> ("01", "Executive Summary")
    """
    heading = (raw_heading or f"Section {idx}").strip()
    if not heading:
        return f"{idx:02d}", f"Section {idx}"

    m_sec = _SECTION_WORD_RE.match(heading)
    if m_sec and m_sec.group(1).strip():
        return f"{idx:02d}", m_sec.group(1).strip()

    m_top = _TOP_NUM_RE.match(heading)
    if m_top and m_top.group(2).strip():
        return f"{idx:02d}", m_top.group(2).strip()

    if _SUB_NUM_RE.match(heading):
        return None, heading

    return f"{idx:02d}", heading


def resolve_template_tokens(text: str, agency_name: str, client_name: str) -> str:
    """Replace {{agency_name}} and {{client_name}} placeholders safely."""
    out = text or ""
    out = out.replace("{{agency_name}}", agency_name or "")
    out = out.replace("{{client_name}}", client_name or "")
    return out.strip()


def extract_template_config(settings_row: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise document template settings with safe defaults."""
    s = settings_row or {}
    agency_name = (s.get("agency_name") or "Another Marketing Agency").strip()
    tagline = (s.get("product_tagline") or "RFP Response Assistant").strip()
    raw_header_logo = (s.get("doc_header_logo") or "").strip()
    brand_logo_light = (s.get("logo_light") or "").strip()

    page_size = (s.get("doc_page_size") or "a4").strip().lower()
    if page_size not in ("a4", "letter"):
        page_size = "a4"

    hdr_pos = (s.get("doc_header_image_position") or "left").strip().lower()
    if hdr_pos not in ("left", "right", "none"):
        hdr_pos = "left"

    ftr_pos = (s.get("doc_footer_image_position") or "none").strip().lower()
    if ftr_pos not in ("left", "center", "right", "none"):
        ftr_pos = "none"

    def _bool(key: str, default: bool) -> bool:
        val = s.get(key)
        if val is None:
            return default
        return bool(val)

    return {
        "agency_name": agency_name,
        "tagline": tagline,
        "accent_color": (s.get("accent_color") or "#0B6670").strip(),
        "page_size": page_size,
        "different_first_page": _bool("doc_different_first_page", True),
        "cover_show_legal_footer": _bool("doc_cover_show_legal_footer", True),
        "show_cover_accent_bar": _bool("doc_show_cover_accent_bar", True),
        "cover_show_tagline": _bool("doc_cover_show_tagline", False),
        "cover_subtitle": (s.get("doc_cover_subtitle") or "Proposal Response").strip(),
        "show_toc": _bool("doc_show_toc", True),
        "show_page_numbers": _bool("doc_show_page_numbers", True),
        "header_text": (s.get("doc_header_text") or "").strip(),
        "header_show_client": _bool("doc_header_show_client", True),
        "header_logo": raw_header_logo or brand_logo_light,
        "cover_logo": brand_logo_light or raw_header_logo,
        "header_image_position": hdr_pos,
        "footer_text": (
            s.get("doc_footer_text")
            if s.get("doc_footer_text") is not None and str(s.get("doc_footer_text")).strip() != ""
            else "Confidential — prepared for {{client_name}}"
        ).strip(),
        "footer_image": (s.get("doc_footer_image") or "").strip(),
        "footer_image_position": ftr_pos,
        "company_legal_name": (s.get("doc_company_legal_name") or "").strip(),
        "company_jurisdiction": (s.get("doc_company_jurisdiction") or "").strip(),
        "company_reg_number": (s.get("doc_company_reg_number") or "").strip(),
        "vat_number": (s.get("doc_vat_number") or "").strip(),
        "registered_address": (s.get("doc_registered_address") or "").strip(),
        "contact_line": (s.get("doc_contact_line") or "").strip(),
        "font_preset": (s.get("font_preset") or "sans").strip().lower(),
    }


def build_legal_footer_line(tpl: Dict[str, Any]) -> str:
    """Assemble statutory footer details into a compact single-line string."""
    parts = []
    if tpl.get("company_legal_name"):
        parts.append(tpl["company_legal_name"])
    if tpl.get("company_jurisdiction"):
        parts.append(tpl["company_jurisdiction"])
    if tpl.get("company_reg_number"):
        parts.append(tpl["company_reg_number"])
    if tpl.get("vat_number"):
        parts.append(tpl["vat_number"])
    if tpl.get("registered_address"):
        parts.append(tpl["registered_address"])
    if tpl.get("contact_line"):
        parts.append(tpl["contact_line"])
    return "  ·  ".join(parts)


def format_uk_date(value: Any, fallback: str = "TBD") -> str:
    """Format YYYY-MM-DD (or ISO timestamp) into crisp UK format e.g. '22 Jan 2027'."""
    if value is None:
        return fallback
    s = str(value).strip()
    if not s:
        return fallback
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if not m:
        return s
    months = (
        "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    )
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if 1 <= month <= 12 and 1 <= day <= 31:
        return f"{day} {months[month - 1]} {year}"
    return s


def decode_raster_data_uri(data_uri: str) -> Optional[io.BytesIO]:
    """Decode base64 PNG/JPEG data URI into a BytesIO buffer; returns None for SVG/invalid data."""
    if not data_uri:
        return None
    if not (
        data_uri.startswith("data:image/png;base64,")
        or data_uri.startswith("data:image/jpeg;base64,")
    ):
        return None
    try:
        raw_b64 = data_uri.split(",", 1)[1]
        img_bytes = base64.b64decode(raw_b64)
        if not img_bytes:
            return None
        return io.BytesIO(img_bytes)
    except Exception:
        return None


def decode_svg_data_uri(data_uri: str) -> Optional[io.BytesIO]:
    """Decode base64 SVG data URI cleanly (blocks DTD/ENTITY declarations)."""
    if not data_uri or not data_uri.startswith("data:image/svg+xml;base64,"):
        return None
    try:
        raw_b64 = data_uri.split(",", 1)[1]
        svg_bytes = base64.b64decode(raw_b64)
        if not svg_bytes or b"<!DOCTYPE" in svg_bytes.upper() or b"<!ENTITY" in svg_bytes.upper():
            return None
        return io.BytesIO(svg_bytes)
    except Exception:
        return None
