"""Self-improving RFP learning engine.

Handles:
1. Auto-classifying win/loss feedback into actionable lessons vs unhelpful noise
   (price, incumbent relationship, timing/cancellation, generic comments).
2. Retrieving non-excluded actionable lessons from past bids for matching services
   so drafting prompts, Red Team assessments, and RFPDetail highlight what to apply.
3. Pulling won-weighted past-proposal excerpts as Tone of Voice (TOV) exemplars
   while strictly honouring per-RFP and per-KB `exclude_from_learning` flags.
4. Building the effective house tone prompt (`{{agency_name}}`, UK English toggle,
   banned cliché list, and won TOV exemplars).
"""

import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

FEEDBACK_CATEGORIES = (
    "actionable",
    "commercial_noise",
    "relationship_noise",
    "timing_scope",
    "unhelpful_other",
)

FEEDBACK_CATEGORY_LABELS = {
    "actionable": "Actionable lesson",
    "commercial_noise": "Price / budget",
    "relationship_noise": "Incumbent / relationship",
    "timing_scope": "Timing / scope / cancelled",
    "unhelpful_other": "Unhelpful / other",
}

_COMMERCIAL_NOISE_RE = re.compile(
    r"\b(price|pricing|cheaper|cheapest|cost|costs|budget|day\s+rate|rate\s+card|fee|fees|undercut|too\s+expensive|lower\s+quote|lowest\s+bid)\b",
    re.IGNORECASE,
)
_RELATIONSHIP_NOISE_RE = re.compile(
    r"\b(incumbent|existing\s+relationship|pre-?existing|already\s+work(?:ing)?\s+with|knew\s+the\s+team|preferred\s+supplier|internal\s+team|in-?house)\b",
    re.IGNORECASE,
)
_TIMING_NOISE_RE = re.compile(
    r"\b(cancelled|canceled|shelved|postponed|paused|deferred|frozen|budget\s+freeze|scope\s+changed|put\s+on\s+hold)\b",
    re.IGNORECASE,
)
_ACTIONABLE_RE = re.compile(
    r"\b(sla|case\s+stud|accreditation|iso\s*27001|cyber\s+essentials|wcag|accessibility|jargon|vague|detail|evidence|metric|timeline|team\s+(?:bios?|structure|cvs?|allocation|experience|members?)|bio|experience|missing|lacked|lack\s+of|needed|clearer|stronger|should\s+have|score|marks|evaluation|framework|nhs|security|gdpr)\b",
    re.IGNORECASE,
)


def classify_feedback_category(text: str) -> str:
    """Heuristically distinguish actionable bid lessons from typical award/loss noise."""
    clean = (text or "").strip()
    if not clean:
        return ""
    has_actionable = bool(_ACTIONABLE_RE.search(clean))
    has_price = bool(_COMMERCIAL_NOISE_RE.search(clean))
    has_rel = bool(_RELATIONSHIP_NOISE_RE.search(clean))
    has_timing = bool(_TIMING_NOISE_RE.search(clean))

    # If the feedback mentions concrete improvements alongside price, keep it actionable
    # so genuine lessons aren't discarded.
    if has_actionable:
        return "actionable"
    if has_timing:
        return "timing_scope"
    if has_rel:
        return "relationship_noise"
    if has_price:
        return "commercial_noise"
    return "unhelpful_other"


def _get_rfp_service_ids(conn: sqlite3.Connection, rfp_id: int) -> List[int]:
    rows = conn.execute("SELECT service_id FROM rfp_services WHERE rfp_id = ?;", (rfp_id,)).fetchall()
    return [int(r["service_id"]) for r in rows]


def generation_engine_keeps_data_local(conn: Optional[sqlite3.Connection] = None) -> bool:
    """True when drafting/assessment prompts stay on this machine (local model or offline mock)."""
    from app.services.llm import resolve_engine

    engine, _, _ = resolve_engine("generation", conn=conn)
    return engine in ("local", "mock")


def get_applicable_learnings(
    conn: sqlite3.Connection,
    rfp_id: Optional[int] = None,
    service_ids: Optional[List[int]] = None,
    limit: int = 5,
    include_local_only: Optional[bool] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """Return (actionable_learnings, suppressed_noise_count).

    Rules:
    - Always skips RFPs with exclude_from_learning = 1 (and the current RFP itself).
    - Skips RFPs under the local-only NDA lock unless include_local_only is true. These
      lessons (client name + feedback) go into other RFPs' prompts, so a locked bid's
      lessons may only reach a local model. When include_local_only is None it is decided
      from the configured generation engine.
    - For lost bids, includes ONLY feedback_category == 'actionable'.
    - For won bids, includes feedback explaining why we won (unless tagged as noise).
    - Ranks matching services first, then weights won notes cleanly alongside loss lessons.
    """
    target_services = set(service_ids or [])
    if not target_services and rfp_id is not None:
        target_services = set(_get_rfp_service_ids(conn, rfp_id))

    if include_local_only is None:
        include_local_only = generation_engine_keeps_data_local(conn)

    params: List[Any] = []
    exclude_clause = "" if include_local_only else "AND COALESCE(r.local_only, 0) = 0"
    if rfp_id is not None:
        exclude_clause += " AND r.id != ?"
        params.append(rfp_id)

    rows = conn.execute(
        f"""
        SELECT r.id, r.client_name, r.status, r.outcome_feedback,
               COALESCE(r.feedback_category, '') AS feedback_category,
               COALESCE(r.learning_note, '') AS learning_note,
               COALESCE(r.exclude_from_learning, 0) AS exclude_from_learning,
               r.updated_at
        FROM rfps r
        WHERE r.status IN ('won', 'lost')
          AND COALESCE(r.exclude_from_learning, 0) = 0
          AND (TRIM(COALESCE(r.learning_note, '')) != '' OR TRIM(COALESCE(r.outcome_feedback, '')) != '')
          {exclude_clause}
        ORDER BY r.id DESC;
        """,
        params,
    ).fetchall()

    svc_rows = conn.execute("SELECT rfp_id, service_id FROM rfp_services;").fetchall()
    rfp_svc_map: Dict[int, set] = {}
    for sr in svc_rows:
        rfp_svc_map.setdefault(int(sr["rfp_id"]), set()).add(int(sr["service_id"]))

    learnings: List[Dict[str, Any]] = []
    suppressed_noise = 0

    for r in rows:
        raw_fb = (r["outcome_feedback"] or "").strip()
        note = (r["learning_note"] or "").strip()
        cat = (r["feedback_category"] or "").strip() or classify_feedback_category(note or raw_fb)
        outcome = (r["status"] or "").lower()

        is_noise = cat in ("commercial_noise", "relationship_noise", "timing_scope", "unhelpful_other")
        if outcome == "lost" and (cat != "actionable" and not note):
            suppressed_noise += 1
            continue
        if is_noise and not note:
            suppressed_noise += 1
            continue

        row_svcs = rfp_svc_map.get(int(r["id"]), set())
        overlap = len(target_services & row_svcs) if target_services else 0
        # Prioritise service overlap, then won patterns / actionable loss lessons
        rank = (overlap * 10) + (2 if outcome == "won" else 1)
        learnings.append({
            "rfp_id": int(r["id"]),
            "client_name": r["client_name"],
            "outcome": outcome,
            "feedback_category": cat or "actionable",
            "category_label": FEEDBACK_CATEGORY_LABELS.get(cat, "Actionable lesson"),
            "takeaway": note or raw_fb,
            "service_overlap": overlap,
            "rank": rank,
        })

    learnings.sort(key=lambda x: (x["rank"], x["rfp_id"]), reverse=True)
    trimmed = [{k: v for k, v in item.items() if k != "rank"} for item in learnings[:limit]]
    return trimmed, suppressed_noise


def get_won_tov_exemplars(
    conn: sqlite3.Connection,
    service_ids: Optional[List[int]] = None,
    limit: int = 2,
    max_chars: int = 550,
) -> List[Dict[str, Any]]:
    """Pull concise style/voice exemplars from non-excluded WON past proposals."""
    s_row = conn.execute("SELECT * FROM settings WHERE id = 1;").fetchone()
    if s_row and "tov_learn_from_won" in s_row.keys() and s_row["tov_learn_from_won"] is not None:
        if not bool(s_row["tov_learn_from_won"]):
            return []

    target_services = set(service_ids or [])
    from app.models import KB_SOURCE_NOT_NDA_LOCKED_SQL

    docs = conn.execute(
        f"""
        SELECT id, title, content, outcome, COALESCE(client_nameable, 1) AS client_nameable
        FROM kb_documents
        WHERE type = 'past_proposal'
          AND outcome = 'won'
          AND COALESCE(exclude_from_learning, 0) = 0
          AND {KB_SOURCE_NOT_NDA_LOCKED_SQL}
        ORDER BY id DESC;
        """
    ).fetchall()

    svc_rows = conn.execute("SELECT kb_document_id, service_id FROM kb_document_services;").fetchall()
    doc_svc_map: Dict[int, set] = {}
    for sr in svc_rows:
        doc_svc_map.setdefault(int(sr["kb_document_id"]), set()).add(int(sr["service_id"]))

    candidates = []
    for d in docs:
        overlap = len(target_services & doc_svc_map.get(int(d["id"]), set())) if target_services else 0
        is_nda = not bool(d["client_nameable"])
        raw_content = (d["content"] or "").strip()
        if is_nda:
            # Strict NDA protection: never pass NDA client names or verbatim proposal text into future prompts
            candidates.append({
                "kb_document_id": int(d["id"]),
                "title": "Confidential client proposal (NDA — excluded from verbatim tone excerpts)",
                "excerpt": "",
                "service_overlap": overlap,
                "nda_restricted": True,
            })
            continue
        # Pick the strongest mid-document narrative paragraph (skip short headings/cover boilerplate)
        paras = [
            re.sub(r"\s+", " ", p.strip())
            for p in re.split(r"\n\s*\n+", raw_content)
            if p.strip() and not p.strip().startswith(("#", "|"))
        ]
        rich = [p for p in paras if len(p) >= 120]
        chosen = rich[len(rich) // 2] if len(rich) >= 2 else (rich[0] if rich else re.sub(r"\s+", " ", raw_content))
        if len(chosen) > max_chars:
            chosen = chosen[:max_chars].rsplit(" ", 1)[0] + "…"
        if not chosen:
            continue
        candidates.append({
            "kb_document_id": int(d["id"]),
            "title": d["title"],
            "excerpt": chosen,
            "service_overlap": overlap,
            "nda_restricted": False,
        })

    candidates.sort(key=lambda x: (not x["nda_restricted"], x["service_overlap"], x["kb_document_id"]), reverse=True)
    return candidates[:limit]


def build_effective_tone_prompt(
    conn: sqlite3.Connection,
    settings_row: Dict[str, Any],
    service_ids: Optional[List[int]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Assemble house tone prompt with {{agency_name}}, UK English, banned phrases, & won exemplars."""
    agency_name = (settings_row.get("agency_name") or "Another Marketing Agency").strip()
    raw_tone = (settings_row.get("tone_of_voice_prompt") or "").replace("{{agency_name}}", agency_name).strip()

    parts: List[str] = []
    if raw_tone:
        parts.append(raw_tone)

    uk_eng = settings_row.get("tov_uk_english")
    if uk_eng is None or bool(uk_eng):
        parts.append("Language: Use natural British English spelling and conventions (e.g. organise, colour, programme, £ GBP, DD MMM YYYY dates).")

    banned_raw = (settings_row.get("tov_banned_phrases") or "").strip()
    if banned_raw:
        phrases = [p.strip() for p in re.split(r"[,;\n]+", banned_raw) if p.strip()]
        if phrases:
            parts.append("Avoid these banned clichés/phrases: " + ", ".join(phrases) + ".")

    exemplars = [ex for ex in get_won_tov_exemplars(conn, service_ids=service_ids, limit=2) if not ex.get("nda_restricted") and ex.get("excerpt")]
    if exemplars:
        ex_lines = [
            "Voice exemplars from PREVIOUSLY WON proposals (mirror tone, pacing, and directness ONLY — never reuse old client names, figures, dates, or specific project claims):"
        ]
        for ex in exemplars:
            ex_lines.append(f"- [{ex['title']}]: \"{ex['excerpt']}\"")
        parts.append("\n".join(ex_lines))

    return "\n\n".join(parts), exemplars
