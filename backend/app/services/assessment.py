"""Optional Brief Compliance Assessment ('Red Team Review').

Design principles:
1. Strictly optional — never auto-run and never blocks exporting or approval.
2. Honest about capabilities — when NO live LLM is configured, reports objective
   structural readiness checks ONLY (blank sections, [MORE INFO REQUIRED] markers,
   unresolved questions/reviewer comments, pricing format check) with NO fake
   keyword-overlap score.
3. Deep buyer-side rubric when a live LLM IS configured — cross-checks every
   requirement clause, commercial schedule, open questions/comments, fluffy
   unsubstantiated claims, missing proof, and cross-section consistency.
"""

import json
import re
import sqlite3
from typing import Any, Dict, List, Tuple

from app.services.llm import LLMProviderError, MOCK_MODEL_NAME, call_model_with_meta, resolve_engine

ASSESSMENT_SYSTEM_PROMPT = """You are a cynical, detail-oriented public/enterprise procurement evaluator conducting a pre-submission Red Team review of an agency's RFP response.

Do NOT be polite or inflate scores. Evaluate strictly against the buyer's exact requirements, commercial totals, and open issues provided.

For EVERY section:
1. Break down each distinct requirement or question in `brief_requirement` into a criterion item:
   - `requirement`: concise clause from the brief
   - `status`: "met" | "partial" | "unmet"
   - `evidence`: short verbatim quote from `our_answer` (or "None")
   - `note`: crisp evaluator remark explaining why marks are earned or lost
2. Flag unsupported marketing fluff (`fluff_warnings`), e.g. "world-class", "passionate", "best-in-class", or metrics with no proof/client context.
3. List concrete `missing_proof` (named roles, SLAs, certifications, metrics, case-study outcomes, or timelines expected by evaluators).
4. List genuine `strengths` grounded in `our_answer` (up to 4 short bullet strings; empty array if none).
5. Provide ONE sharp `rewrite_hint` describing the exact edit that adds the most evaluation marks.
6. Score 0-100:
   - 80-100 ("meets"): Directly answers every clause with concrete evidence and zero gaps.
   - 45-79 ("partial"): Addresses the gist but misses clauses, evidence, or contains fluff/vagueness.
   - 0-44 ("missing"): Blank, off-topic, omits core asks, or relies on unresolved placeholders.

Across the ENTIRE bid, also assess:
- `executive_verdict`: blunt 2-sentence buyer-side take
- `top_risks`: up to 3 specific bid-losing risks
- `win_themes`: up to 3 genuine differentiators grounded in the draft (do NOT invent strengths)
- `cross_section_issues`: contradictions, tone drift, budget/pricing mismatches, unaddressed reviewer comments, or any repeated mistakes listed in `past_bid_lessons_to_check`.

Output valid JSON ONLY matching this exact schema:
{
  "executive_verdict": "...",
  "top_risks": ["..."],
  "win_themes": ["..."],
  "cross_section_issues": ["..."],
  "sections": [
    {
      "section_id": 1,
      "status": "meets|partial|missing",
      "score": 72,
      "criteria": [
        { "requirement": "...", "status": "met|partial|unmet", "evidence": "...", "note": "..." }
      ],
      "strengths": ["..."],
      "fluff_warnings": ["..."],
      "missing_proof": ["..."],
      "rewrite_hint": "..."
    }
  ]
}"""


def _structural_section_check(
    sec: Dict[str, Any],
    open_q_items: List[str],
    open_c_items: List[str],
) -> Dict[str, Any]:
    """Objective, deterministic readiness check — intentionally assigns NO fake quality score."""
    sec_id = sec["id"]
    heading = sec.get("heading") or f"Section {sec_id}"
    answer = (sec.get("final_content") or sec.get("draft_content") or "").strip()
    word_count = len(answer.split())
    classification = (sec.get("classification") or "").lower()

    issues: List[str] = []
    blockers = 0

    if not answer:
        return {
            "section_id": sec_id,
            "heading": heading,
            "status": "missing",
            "score": None,
            "word_count": 0,
            "criteria": [],
            "strengths": [],
            "gaps": ["Section has no drafted or final response yet."],
            "fluff_warnings": [],
            "missing_proof": [],
            "rewrite_hint": "Draft or paste a response before exporting.",
            "hard_capped": True,
            "hard_cap_max": 0,
        }

    markers = re.findall(r"\[MORE INFO REQUIRED:\s*([^\]]+)\]", answer)
    for m in markers[:5]:
        issues.append(f"Unresolved marker: {m.strip()}")
        blockers += 1

    if open_q_items:
        issues.append(f"{len(open_q_items)} open question{'s' if len(open_q_items) != 1 else ''} awaiting answers.")
        blockers += 1

    if open_c_items:
        issues.append(f"{len(open_c_items)} open reviewer comment{'s' if len(open_c_items) != 1 else ''} unresolved.")

    if classification == "pricing" and not re.search(r"£[\d,]+(?:\.\d{2})?", answer):
        issues.append("Pricing section does not appear to contain formatted GBP (£) figures.")

    if word_count < 15:
        issues.append(f"Very brief content ({word_count} words) — verify it answers the full requirement.")

    strengths: List[str] = []
    if word_count >= 15:
        strengths.append(f"Draft present ({word_count} words).")
    if classification == "pricing" and re.search(r"£[\d,]+\.\d{2}", answer):
        strengths.append("Contains exact formatted GBP (£) figures.")
    if not markers and not open_q_items and not open_c_items:
        strengths.append("No unresolved markers, open questions, or open comments.")

    hard_cap_max = 100
    hard_capped = False
    if markers:
        hard_cap_max = min(hard_cap_max, 45)
        hard_capped = True
    if open_q_items:
        hard_cap_max = min(hard_cap_max, 55)
        hard_capped = True
    if open_c_items:
        hard_cap_max = min(hard_cap_max, 75)

    if blockers > 0:
        st = "missing" if markers else "partial"
        hint = "Resolve the flagged placeholder(s) or open question(s) before final sign-off."
    elif issues:
        st = "partial"
        hint = "Review the warnings above, then run an AI assessment once a live provider is connected."
    else:
        st = "ready"
        hint = "Structurally complete. Connect a live LLM in Settings to score answer quality against the brief."

    return {
        "section_id": sec_id,
        "heading": heading,
        "status": st,
        "score": None,
        "word_count": word_count,
        "criteria": [],
        "strengths": strengths,
        "gaps": issues,
        "fluff_warnings": [],
        "missing_proof": [],
        "rewrite_hint": hint,
        "hard_capped": hard_capped,
        "hard_cap_max": hard_cap_max,
    }


def _extract_json_object(raw: str) -> Dict[str, Any]:
    cleaned = (raw or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    first = cleaned.find("{")
    last = cleaned.rfind("}")
    if first != -1 and last != -1 and last > first:
        cleaned = cleaned[first:last + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object")
    return parsed


def _pricing_summary_for_evaluator(conn: sqlite3.Connection, rfp_row: sqlite3.Row) -> Dict[str, Any]:
    from app.api.rfp_extras import compute_rfp_pricing
    try:
        p = compute_rfp_pricing(conn, rfp_row)
        return {
            "line_count": sum(1 for ln in p["lines"] if ln["included"]),
            "net_ex_vat": p["totals"]["net_ex_vat"],
            "vat_mode": p["vat_mode"],
            "total_inc_vat": p["totals"]["total_inc_vat"],
            "effective_discount_pct": p["totals"]["effective_discount_pct"],
            "discount_reason": p["discount_reason"],
        }
    except Exception:
        return {}


def get_assessment_engine_info(conn: sqlite3.Connection, local_only: bool = False) -> Dict[str, Any]:
    engine, model, _ = resolve_engine("generation", conn=conn)
    ai_available = engine != "mock"
    blocked_by_nda = bool(local_only and engine not in ("local", "mock"))
    return {
        "ai_available": ai_available and not blocked_by_nda,
        "blocked_by_nda": blocked_by_nda,
        "engine": engine,
        "model": model,
    }


def assess_rfp_against_brief(
    conn: sqlite3.Connection,
    rfp_id: int,
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Run optional structural readiness checks + deep AI rubric evaluation when a live LLM is configured."""
    rfp = conn.execute("SELECT * FROM rfps WHERE id = ?;", (rfp_id,)).fetchone()
    sections = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM rfp_sections WHERE rfp_id = ? ORDER BY sort_order ASC, id ASC;",
            (rfp_id,),
        ).fetchall()
    ]
    svc_names = [
        r["name"]
        for r in conn.execute(
            "SELECT s.name FROM services s JOIN rfp_services rs ON rs.service_id = s.id WHERE rs.rfp_id = ? ORDER BY s.name ASC;",
            (rfp_id,),
        ).fetchall()
    ]
    oq_rows = conn.execute(
        "SELECT section_id, question FROM open_questions WHERE rfp_id = ? AND status = 'open' ORDER BY id ASC;",
        (rfp_id,),
    ).fetchall()
    oq_map: Dict[int, List[str]] = {}
    for r in oq_rows:
        oq_map.setdefault(r["section_id"], []).append(r["question"])

    oc_rows = conn.execute(
        "SELECT section_id, body FROM rfp_comments WHERE rfp_id = ? AND status = 'open' ORDER BY id ASC;",
        (rfp_id,),
    ).fetchall()
    oc_map: Dict[Any, List[str]] = {}
    for r in oc_rows:
        oc_map.setdefault(r["section_id"], []).append(r["body"])

    # 1. Objective structural baseline (never fabricates a numeric quality score)
    det_sections = [
        _structural_section_check(s, oq_map.get(s["id"], []), oc_map.get(s["id"], []))
        for s in sections
    ]

    engine, model, _ = resolve_engine("generation", conn=conn)
    meta = {"engine": "mock", "model": MOCK_MODEL_NAME}
    total_open_comments = len(oc_rows)

    # 2. If NO live LLM is configured, return honest structural checks only (no fake score!)
    if engine == "mock" or not sections:
        clean_sections = [
            {k: v for k, v in s.items() if k not in ("hard_capped", "hard_cap_max")}
            for s in det_sections
        ]
        ready_cnt = sum(1 for s in clean_sections if s["status"] == "ready")
        partial_cnt = sum(1 for s in clean_sections if s["status"] == "partial")
        missing_cnt = sum(1 for s in clean_sections if s["status"] == "missing")

        verdict = (
            "Blockers found"
            if missing_cnt > 0
            else ("Minor items to check" if (partial_cnt > 0 or total_open_comments > 0) else "Structurally ready")
        )
        summary = (
            f"No live AI model is configured, so only deterministic readiness checks ran (no quality score was guessed). "
            f"{ready_cnt} of {len(clean_sections)} section{'s' if len(clean_sections) != 1 else ''} look{'s' if len(clean_sections) == 1 else ''} structurally complete, "
            f"{partial_cnt} ha{'s' if partial_cnt == 1 else 've'} warning{'s' if partial_cnt != 1 else ''}, "
            f"and {missing_cnt} ha{'s' if missing_cnt == 1 else 've'} blank content or unresolved markers."
        )
        if total_open_comments > 0:
            summary += f" {total_open_comments} reviewer comment{'s remain' if total_open_comments != 1 else ' remains'} open."
        if oc_map.get(None):
            summary += f" ({len(oc_map[None])} general, not tied to a single section.)"

        report = {
            "rfp_id": rfp_id,
            "mode": "structural_only",
            "ai_available": False,
            "overall_score": None,
            "verdict": verdict,
            "executive_verdict": summary,
            "top_risks": [],
            "win_themes": [],
            "cross_section_issues": [],
            "counts": {
                "total": len(clean_sections),
                "meets": ready_cnt,
                "partial": partial_cnt,
                "missing": missing_cnt,
                "open_comments": total_open_comments,
            },
            "sections": clean_sections,
            "engine": "mock",
            "model": MOCK_MODEL_NAME,
        }
        conn.execute(
            """
            INSERT INTO rfp_assessments (rfp_id, overall_score, verdict, engine, model, report_json)
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (rfp_id, -1, verdict, report["engine"], report["model"], json.dumps(report)),
        )
        conn.commit()
        return report, meta

    # 3. Deep buyer-side Red Team evaluation via live LLM
    from app.services.learning import get_applicable_learnings
    rfp_svc_ids = [
        int(r["service_id"])
        for r in conn.execute("SELECT service_id FROM rfp_services WHERE rfp_id = ?;", (rfp_id,)).fetchall()
    ]
    past_learnings, _ = get_applicable_learnings(conn, rfp_id=rfp_id, service_ids=rfp_svc_ids, limit=5)
    evaluator_context = {
        "client_name": rfp["client_name"],
        "services": svc_names,
        "estimated_budget_gbp": float(rfp["value"]) if rfp["value"] is not None else None,
        "budget_type": rfp["budget_type"] or "fixed",
        "deadline": rfp["deadline"],
        "pricing_builder_summary": _pricing_summary_for_evaluator(conn, rfp),
        "past_bid_lessons_to_check": [
            f"[{ln['outcome'].upper()} — {ln['client_name']}] {ln['takeaway']}" for ln in past_learnings
        ],
        "general_open_comments": oc_map.get(None, []),
        "sections": [
            {
                "section_id": s["id"],
                "heading": s["heading"],
                "classification": s.get("classification") or "unknown",
                "brief_requirement": s.get("original_text") or "",
                "our_answer": (s.get("final_content") or s.get("draft_content") or "").strip(),
                "open_questions": oq_map.get(s["id"], []),
                "open_reviewer_comments": oc_map.get(s["id"], []),
            }
            for s in sections
        ],
    }

    raw_out, meta = call_model_with_meta(
        task_type="generation",
        prompt=f"Evaluate this complete bid submission rigorously against the brief:\n\n{json.dumps(evaluator_context, indent=2)}",
        system_prompt=ASSESSMENT_SYSTEM_PROMPT,
        conn=conn,
    )

    try:
        parsed = _extract_json_object(raw_out)
        llm_sections = parsed.get("sections")
        if not isinstance(llm_sections, list):
            raise ValueError("Missing 'sections' array in evaluator JSON")
    except (ValueError, KeyError, TypeError) as exc:
        raise LLMProviderError(meta.get("engine", engine), meta.get("model", model), f"invalid evaluator JSON: {exc}") from exc

    llm_by_id = {}
    for item in llm_sections:
        if isinstance(item, dict) and "section_id" in item:
            try:
                llm_by_id[int(item["section_id"])] = item
            except (TypeError, ValueError):
                continue

    merged_sections: List[Dict[str, Any]] = []
    for d in det_sections:
        cap_max = d["hard_cap_max"]
        llm_item = llm_by_id.get(d["section_id"])
        if d["word_count"] == 0:
            merged_sections.append({
                **{k: v for k, v in d.items() if k not in ("hard_capped", "hard_cap_max")},
                "score": 0,
                "status": "missing",
            })
            continue

        if llm_item:
            try:
                raw_score = int(round(float(llm_item.get("score", 50))))
            except (TypeError, ValueError):
                raw_score = 50
            bounded_score = max(0, min(100, min(raw_score, cap_max)))
            raw_status = str(llm_item.get("status") or "").lower().strip()
            if bounded_score >= 80 and not d["hard_capped"] and raw_status == "meets":
                st = "meets"
            elif bounded_score >= 45:
                st = "partial"
            else:
                st = "missing"

            criteria_clean = []
            for cr in (llm_item.get("criteria") or [])[:12]:
                if not isinstance(cr, dict):
                    continue
                c_st = str(cr.get("status") or "partial").lower().strip()
                if c_st not in ("met", "partial", "unmet"):
                    c_st = "partial"
                criteria_clean.append({
                    "requirement": str(cr.get("requirement") or "").strip(),
                    "status": c_st,
                    "evidence": str(cr.get("evidence") or "None").strip(),
                    "note": str(cr.get("note") or "").strip(),
                })

            gaps_combined = list(dict.fromkeys(
                [str(x).strip() for x in (llm_item.get("missing_proof") or []) if str(x).strip()]
                + d["gaps"]
            ))[:8]

            merged_sections.append({
                "section_id": d["section_id"],
                "heading": d["heading"],
                "status": st,
                "score": bounded_score,
                "word_count": d["word_count"],
                "criteria": criteria_clean,
                "strengths": [str(x).strip() for x in (llm_item.get("strengths") or []) if str(x).strip()][:4],
                "gaps": gaps_combined,
                "fluff_warnings": [str(x).strip() for x in (llm_item.get("fluff_warnings") or []) if str(x).strip()][:5],
                "missing_proof": [str(x).strip() for x in (llm_item.get("missing_proof") or []) if str(x).strip()][:6],
                "rewrite_hint": str(llm_item.get("rewrite_hint") or d["rewrite_hint"]).strip(),
            })
        else:
            fallback_score = min(50, cap_max)
            merged_sections.append({
                **{k: v for k, v in d.items() if k not in ("hard_capped", "hard_cap_max")},
                "score": fallback_score,
                "status": "missing" if fallback_score < 45 else "partial",
            })

    overall_score = round(sum(s["score"] for s in merged_sections) / len(merged_sections)) if merged_sections else 0
    meets_cnt = sum(1 for s in merged_sections if s["status"] == "meets")
    partial_cnt = sum(1 for s in merged_sections if s["status"] == "partial")
    missing_cnt = sum(1 for s in merged_sections if s["status"] == "missing")

    if missing_cnt > 0 or overall_score < 50:
        verdict = "Not ready — gaps remain"
    elif partial_cnt > 0 or total_open_comments > 0 or overall_score < 80:
        verdict = "Needs targeted edits"
    else:
        verdict = "Strong bid — ready for final review"

    exec_verdict = str(parsed.get("executive_verdict") or "").strip() or (
        f"{meets_cnt} of {len(merged_sections)} sections meet the brief, {partial_cnt} need tightening, "
        f"and {missing_cnt} have critical gaps."
    )

    report = {
        "rfp_id": rfp_id,
        "mode": "ai_rubric",
        "ai_available": True,
        "overall_score": overall_score,
        "verdict": verdict,
        "executive_verdict": exec_verdict,
        "top_risks": [str(x).strip() for x in (parsed.get("top_risks") or []) if str(x).strip()][:4],
        "win_themes": [str(x).strip() for x in (parsed.get("win_themes") or []) if str(x).strip()][:4],
        "cross_section_issues": [str(x).strip() for x in (parsed.get("cross_section_issues") or []) if str(x).strip()][:5],
        "counts": {
            "total": len(merged_sections),
            "meets": meets_cnt,
            "partial": partial_cnt,
            "missing": missing_cnt,
            "open_comments": total_open_comments,
        },
        "sections": merged_sections,
        "engine": meta.get("engine", engine),
        "model": meta.get("model", model),
    }

    conn.execute(
        """
        INSERT INTO rfp_assessments (rfp_id, overall_score, verdict, engine, model, report_json)
        VALUES (?, ?, ?, ?, ?, ?);
        """,
        (rfp_id, overall_score, verdict, report["engine"], report["model"], json.dumps(report)),
    )
    conn.commit()
    return report, meta


def get_latest_assessment(conn: sqlite3.Connection, rfp_id: int) -> Any:
    row = conn.execute(
        "SELECT report_json, created_at FROM rfp_assessments WHERE rfp_id = ? ORDER BY id DESC LIMIT 1;",
        (rfp_id,),
    ).fetchone()
    if not row:
        return None
    data = json.loads(row["report_json"])
    data["created_at"] = row["created_at"]
    return data
