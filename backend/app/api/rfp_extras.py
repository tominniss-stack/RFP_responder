"""API routes for review comments, final approval workflow, case-by-case RFP pricing
& discounts, KB archiving, and client-ready .docx export.
"""

import json
import os
import re
import sqlite3
import time
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.database import get_db
from app.schemas import (
    ApprovalUpdate,
    RFPPriceLineCreate,
    RFPPriceLineUpdate,
    RFPPricingSettingsUpdate,
    ReviewCommentCreate,
    ReviewCommentResponse,
    ReviewCommentUpdate,
)
from app.services.assessment import (
    assess_rfp_against_brief,
    get_assessment_engine_info,
    get_latest_assessment,
)
from app.services.auth import Principal, enforce_ai_rate_limit, enforce_endpoint_rate_limit, get_auth_mode, get_current_principal, record_audit_event, record_rfp_contributor, require_roles
from app.services.docx_export import build_rfp_docx_bytes
from app.services.learning import FEEDBACK_CATEGORY_LABELS, get_applicable_learnings, get_won_tov_exemplars
from app.services.llm import LLMProviderError, resolve_engine
from app.services.pdf_export import build_rfp_pdf_bytes
from app.services.review import bid_content_version
from app.services.vector_store import sync_vector_store_from_db

router = APIRouter(tags=["RFP Workflow & Pricing"])

DISCOUNT_APPROVAL_THRESHOLD_PCT = 15.0


def _ensure_rfp(conn: sqlite3.Connection, rfp_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM rfps WHERE id = ?;", (rfp_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="RFP not found")
    return row


def _seed_price_lines_from_master(conn: sqlite3.Connection, rfp_id: int) -> int:
    """Populate rfp_price_lines from master price_items for linked services (missing only)."""
    existing_ids = {
        r["price_item_id"]
        for r in conn.execute(
            "SELECT price_item_id FROM rfp_price_lines WHERE rfp_id = ? AND price_item_id IS NOT NULL;",
            (rfp_id,),
        ).fetchall()
    }
    master_rows = conn.execute(
        """
        SELECT p.id, p.description, p.unit, p.amount
        FROM price_items p
        JOIN rfp_services rs ON rs.service_id = p.service_id
        WHERE rs.rfp_id = ?
        ORDER BY p.id ASC;
        """,
        (rfp_id,),
    ).fetchall()
    inserted = 0
    for idx, m in enumerate(master_rows, start=1):
        if m["id"] in existing_ids:
            continue
        conn.execute(
            """
            INSERT INTO rfp_price_lines
                (rfp_id, price_item_id, description, unit, master_amount, override_amount, quantity, line_discount_pct, included, sort_order)
            VALUES (?, ?, ?, ?, ?, NULL, 1, 0, 1, ?);
            """,
            (rfp_id, m["id"], m["description"], m["unit"], float(m["amount"]), idx),
        )
        inserted += 1
    return inserted


def _to_dec(val: Any) -> Decimal:
    return Decimal(str(val if val is not None else 0))


def _round_money(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _reset_approval_if_approved(
    conn: sqlite3.Connection,
    rfp_id: int,
    principal: Principal,
    reason: str,
) -> None:
    """Record a pricing edit and reset any approval.

    Call it before anything commits (record_audit_event does), so the price change, the editor's name
    and the reset are saved together or not at all.
    """
    record_rfp_contributor(conn, rfp_id, principal, invalidate_approval=True, reason=reason)
    conn.commit()


def _export_needs_approval(conn: sqlite3.Connection) -> bool:
    """True when REQUIRE_APPROVAL_TO_EXPORT=1 or settings.require_approval_for_export=1."""
    if os.environ.get("REQUIRE_APPROVAL_TO_EXPORT", "").strip() == "1":
        return True
    s_row = conn.execute("SELECT COALESCE(require_approval_for_export, 0) FROM settings WHERE id = 1;").fetchone()
    return bool(s_row and s_row[0])


def _enforce_export_gate(conn: sqlite3.Connection, rfp: sqlite3.Row, *, draft_watermark: bool = False, strip_markers: bool = False) -> None:
    """Refuse to export an unapproved bid when the workspace requires approval first."""
    if not _export_needs_approval(conn):
        return
    if draft_watermark and not strip_markers:
        return
    approval_status = (rfp["approval_status"] or "draft") if "approval_status" in rfp.keys() else "draft"
    if approval_status != "approved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Export gate active: proposal must be approved before exporting a non-draft client file (or enable DRAFT watermark).",
        )
    if strip_markers:
        sec_rows = conn.execute("SELECT draft_content, final_content FROM rfp_sections WHERE rfp_id = ?;", (rfp["id"],)).fetchall()
        has_markers = any("[MORE INFO REQUIRED:" in (sr["final_content"] or sr["draft_content"] or "") for sr in sec_rows)
        if has_markers:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Export gate active: cannot strip unresolved [MORE INFO REQUIRED] markers until gaps are resolved.",
            )


def compute_rfp_pricing(conn: sqlite3.Connection, rfp_row: sqlite3.Row) -> Dict[str, Any]:
    """Compute exact deterministic commercial totals for an RFP without mutating master rates."""
    rfp_id = rfp_row["id"]
    rows = conn.execute(
        "SELECT * FROM rfp_price_lines WHERE rfp_id = ? ORDER BY sort_order ASC, id ASC;",
        (rfp_id,),
    ).fetchall()

    lines: List[Dict[str, Any]] = []
    master_subtotal = Decimal("0.00")
    lines_subtotal_before_discount = Decimal("0.00")
    line_discounts_total = Decimal("0.00")
    one_off_net = Decimal("0.00")
    day_rate_net = Decimal("0.00")
    monthly_retainer_net = Decimal("0.00")
    unit_types_seen = set()
    total_cost = Decimal("0.00")
    has_cost_data = False
    included_lines_count = 0
    costed_lines_count = 0

    for r in rows:
        qty = _to_dec(r["quantity"] or 1)
        master_amt = _round_money(_to_dec(r["master_amount"] or 0))
        override_amt = _round_money(_to_dec(r["override_amount"])) if r["override_amount"] is not None else None
        cost_rate = _round_money(_to_dec(r["cost_rate"])) if ("cost_rate" in r.keys() and r["cost_rate"] is not None) else None
        line_vat_rate = (r["vat_rate"] or "").strip() if "vat_rate" in r.keys() else ""
        effective_unit = override_amt if override_amt is not None else master_amt
        line_disc_pct = _to_dec(r["line_discount_pct"] or 0)
        included = bool(r["included"])

        line_master_total = _round_money(master_amt * qty)
        line_pre_disc = _round_money(effective_unit * qty)
        line_disc_amt = _round_money(line_pre_disc * (line_disc_pct / Decimal("100")))
        line_net = max(Decimal("0.00"), line_pre_disc - line_disc_amt)

        if included:
            included_lines_count += 1
            master_subtotal += line_master_total
            lines_subtotal_before_discount += line_pre_disc
            line_discounts_total += line_disc_amt
            u = (r["unit"] or "fixed").strip().lower()
            unit_types_seen.add(u)
            if u == "monthly retainer":
                monthly_retainer_net += line_net
            elif u == "day rate":
                day_rate_net += line_net
            else:
                one_off_net += line_net
            if cost_rate is not None:
                has_cost_data = True
                costed_lines_count += 1
                total_cost += _round_money(cost_rate * qty)

        lines.append({
            "id": r["id"],
            "rfp_id": r["rfp_id"],
            "price_item_id": r["price_item_id"],
            "description": r["description"],
            "unit": r["unit"],
            "master_amount": float(master_amt),
            "override_amount": float(override_amt) if override_amt is not None else None,
            "cost_rate": float(cost_rate) if cost_rate is not None else None,
            "vat_rate": line_vat_rate,
            "effective_unit": float(effective_unit),
            "delta_vs_master": float(_round_money(effective_unit - master_amt)),
            "quantity": float(qty),
            "line_discount_pct": float(line_disc_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "line_net": float(line_net),
            "discount_reason": r["discount_reason"] or "",
            "internal_note": r["internal_note"] or "",
            "included": included,
        })

    subtotal_after_lines = max(Decimal("0.00"), lines_subtotal_before_discount - line_discounts_total)
    discount_type = (rfp_row["discount_type"] or "none") if "discount_type" in rfp_row.keys() else "none"
    discount_value = _to_dec(rfp_row["discount_value"] or 0) if "discount_value" in rfp_row.keys() else Decimal("0")
    discount_reason = (rfp_row["discount_reason"] or "") if "discount_reason" in rfp_row.keys() else ""
    discount_internal_note = (rfp_row["discount_internal_note"] or "") if "discount_internal_note" in rfp_row.keys() else ""
    vat_mode = (rfp_row["vat_mode"] or "ex_vat") if "vat_mode" in rfp_row.keys() else "ex_vat"

    if discount_type == "percent":
        bid_discount_amt = _round_money(subtotal_after_lines * (min(discount_value, Decimal("100")) / Decimal("100")))
    elif discount_type == "fixed":
        bid_discount_amt = _round_money(min(discount_value, subtotal_after_lines))
    else:
        bid_discount_amt = Decimal("0.00")

    net_ex_vat = max(Decimal("0.00"), subtotal_after_lines - bid_discount_amt)

    # Line-level UK VAT calculation (apportioning whole-bid discount proportionally)
    default_line_vat = "standard_20" if vat_mode == "uk_20" else ("exempt" if vat_mode == "exempt" else "zero_0")
    std_net = Decimal("0.00")
    zero_net = Decimal("0.00")
    exempt_net = Decimal("0.00")
    has_line_vat_overrides = False
    for ln in lines:
        if not ln["included"]:
            continue
        eff_rate = ln["vat_rate"] or default_line_vat
        if ln["vat_rate"]:
            has_line_vat_overrides = True
        ln_net_dec = _to_dec(ln["line_net"])
        apportioned_net = (
            ln_net_dec * (net_ex_vat / subtotal_after_lines)
            if subtotal_after_lines > 0
            else Decimal("0.00")
        )
        if eff_rate == "standard_20":
            std_net += apportioned_net
        elif eff_rate == "exempt":
            exempt_net += apportioned_net
        else:
            zero_net += apportioned_net

    std_net = _round_money(std_net)
    zero_net = _round_money(zero_net)
    exempt_net = _round_money(exempt_net)
    # Reconcile any 1p independent-bucket rounding residual onto the largest active bucket
    # so std_net + zero_net + exempt_net == net_ex_vat exactly.
    bucket_residual = net_ex_vat - (std_net + zero_net + exempt_net)
    if bucket_residual != Decimal("0.00"):
        if std_net >= zero_net and std_net >= exempt_net and std_net > Decimal("0.00"):
            std_net += bucket_residual
        elif zero_net >= exempt_net and zero_net > Decimal("0.00"):
            zero_net += bucket_residual
        elif exempt_net > Decimal("0.00"):
            exempt_net += bucket_residual
    vat_amount = _round_money(std_net * Decimal("0.20"))
    total_inc_vat = net_ex_vat + vat_amount

    vat_breakdown = {
        "standard_20_net": float(std_net),
        "standard_20_vat": float(vat_amount),
        "zero_0_net": float(zero_net),
        "exempt_net": float(exempt_net),
        "has_line_vat_overrides": has_line_vat_overrides,
    }

    total_saving_vs_master = max(Decimal("0.00"), master_subtotal - net_ex_vat)
    effective_discount_pct = (
        float(((total_saving_vs_master / master_subtotal) * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
        if master_subtotal > 0
        else 0.0
    )

    margin_complete = included_lines_count > 0 and costed_lines_count == included_lines_count
    gross_margin_gbp = float(_round_money(net_ex_vat - total_cost)) if has_cost_data else None
    gross_margin_pct = (
        float((((net_ex_vat - total_cost) / net_ex_vat) * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
        if (has_cost_data and net_ex_vat > 0)
        else None
    )

    return {
        "lines": lines,
        "discount_type": discount_type,
        "discount_value": float(_round_money(discount_value)),
        "discount_reason": discount_reason,
        "discount_internal_note": discount_internal_note,
        "vat_mode": vat_mode,
        "totals": {
            "master_subtotal": float(master_subtotal),
            "subtotal_after_lines": float(subtotal_after_lines),
            "bid_discount_amount": float(bid_discount_amt),
            "net_ex_vat": float(net_ex_vat),
            "vat_amount": float(vat_amount),
            "total_inc_vat": float(total_inc_vat),
            "total_saving_vs_master": float(total_saving_vs_master),
            "effective_discount_pct": effective_discount_pct,
            "needs_approval": effective_discount_pct >= DISCOUNT_APPROVAL_THRESHOLD_PCT,
            "approval_threshold_pct": DISCOUNT_APPROVAL_THRESHOLD_PCT,
            "has_cost_data": has_cost_data,
            "margin_complete": margin_complete,
            "costed_lines_count": costed_lines_count,
            "included_lines_count": included_lines_count,
            "total_cost": float(total_cost) if has_cost_data else None,
            "gross_margin_gbp": gross_margin_gbp,
            "gross_margin_pct": gross_margin_pct,
            "below_margin_floor": bool(margin_complete and gross_margin_pct is not None and gross_margin_pct < 25.0),
            "high_value_approval": bool(net_ex_vat >= Decimal("50000.00")),
            "one_off_net": float(one_off_net),
            "day_rate_net": float(day_rate_net),
            "monthly_retainer_net": float(monthly_retainer_net),
            "has_mixed_units": len(unit_types_seen) > 1,
            "vat_breakdown": vat_breakdown,
        },
    }


def _render_commercial_markdown(pricing: Dict[str, Any]) -> str:
    """Render exact client-safe Markdown commercial schedule (zero internal notes)."""
    included_lines = [ln for ln in pricing["lines"] if ln["included"]]
    if not included_lines:
        return "[MORE INFO REQUIRED: No commercial line items selected for this proposal]"

    md = [
        "| Item | Unit | Qty | Rate | Discount | Line Total |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for ln in included_lines:
        disc_str = f"{ln['line_discount_pct']:.0f}%" if ln["line_discount_pct"] > 0 else "—"
        qty_str = f"{ln['quantity']:g}"
        md.append(
            f"| {ln['description']} | {ln['unit']} | {qty_str} | £{ln['effective_unit']:,.2f} | {disc_str} | £{ln['line_net']:,.2f} |"
        )

    t = pricing["totals"]
    summary = []
    if t.get("has_mixed_units"):
        unit_parts = []
        if t.get("one_off_net", 0) > 0:
            unit_parts.append(f"One-off fixed: £{t['one_off_net']:,.2f}")
        if t.get("day_rate_net", 0) > 0:
            unit_parts.append(f"Day-rate estimate: £{t['day_rate_net']:,.2f}")
        if t.get("monthly_retainer_net", 0) > 0:
            unit_parts.append(f"Monthly retainer (MRR): £{t['monthly_retainer_net']:,.2f}/mo")
        if unit_parts:
            summary.append("**Fee structure breakdown (pre-bid-discount):** " + " · ".join(unit_parts))
    summary.append(f"**Subtotal:** £{t['subtotal_after_lines']:,.2f}")
    if t["bid_discount_amount"] > 0:
        reason = f" ({pricing['discount_reason']})" if pricing["discount_reason"] else ""
        label = (
            f"{pricing['discount_value']:g}%"
            if pricing["discount_type"] == "percent"
            else f"£{pricing['discount_value']:,.2f}"
        )
        summary.append(f"**Bid discount{reason} — {label}:** −£{t['bid_discount_amount']:,.2f}")

    vb = t.get("vat_breakdown") or {}
    if vb.get("has_line_vat_overrides"):
        summary.append(f"**Net (ex-VAT):** £{t['net_ex_vat']:,.2f}")
        if vb.get("standard_20_net", 0) > 0:
            summary.append(f"**UK VAT (20% on £{vb['standard_20_net']:,.2f}):** £{vb['standard_20_vat']:,.2f}")
        if vb.get("zero_0_net", 0) > 0:
            summary.append(f"**Zero-rated supplies (0% VAT):** £{vb['zero_0_net']:,.2f}")
        if vb.get("exempt_net", 0) > 0:
            summary.append(f"**VAT-exempt supplies:** £{vb['exempt_net']:,.2f}")
        summary.append(f"**Total (inc-VAT):** £{t['total_inc_vat']:,.2f}")
    elif pricing["vat_mode"] == "uk_20":
        summary.append(f"**Net (ex-VAT):** £{t['net_ex_vat']:,.2f}")
        summary.append(f"**UK VAT (20%):** £{t['vat_amount']:,.2f}")
        summary.append(f"**Total (inc-VAT):** £{t['total_inc_vat']:,.2f}")
    elif pricing["vat_mode"] == "exempt":
        summary.append(f"**Total (VAT exempt):** £{t['net_ex_vat']:,.2f}")
    else:
        summary.append(f"**Total (ex-VAT):** £{t['net_ex_vat']:,.2f}")

    return "\n".join(md) + "\n\n" + "\n".join(summary)


# ---------------------------------------------------------------------------
# 1. Review Comments (viewers CAN add & resolve feedback)
# ---------------------------------------------------------------------------

@router.get("/rfps/{rfp_id}/comments", response_model=List[ReviewCommentResponse])
def list_review_comments(rfp_id: int, conn: sqlite3.Connection = Depends(get_db)):
    _ensure_rfp(conn, rfp_id)
    rows = conn.execute(
        "SELECT * FROM rfp_comments WHERE rfp_id = ? ORDER BY id ASC;",
        (rfp_id,),
    ).fetchall()
    return [dict(r) for r in rows]


@router.post("/rfps/{rfp_id}/comments", response_model=ReviewCommentResponse, status_code=status.HTTP_201_CREATED)
def create_review_comment(
    rfp_id: int,
    payload: ReviewCommentCreate,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    _ensure_rfp(conn, rfp_id)
    body = payload.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="Comment cannot be blank.")
    if payload.section_id is not None:
        sec = conn.execute(
            "SELECT id FROM rfp_sections WHERE id = ? AND rfp_id = ?;",
            (payload.section_id, rfp_id),
        ).fetchone()
        if not sec:
            raise HTTPException(status_code=404, detail="Section not found for this RFP.")

    cur = conn.execute(
        """
        INSERT INTO rfp_comments (rfp_id, section_id, author_email, author_role, body, status)
        VALUES (?, ?, ?, ?, ?, 'open');
        """,
        (rfp_id, payload.section_id, principal.email, principal.role, body),
    )
    cid = cur.lastrowid
    conn.commit()
    record_audit_event(conn, principal, "rfp.comment_add", "rfp", str(rfp_id), f"Review comment #{cid}")
    row = conn.execute("SELECT * FROM rfp_comments WHERE id = ?;", (cid,)).fetchone()
    return dict(row)


@router.patch("/rfps/{rfp_id}/comments/{comment_id}", response_model=ReviewCommentResponse)
def update_review_comment(
    rfp_id: int,
    comment_id: int,
    payload: ReviewCommentUpdate,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    _ensure_rfp(conn, rfp_id)
    existing = conn.execute(
        "SELECT * FROM rfp_comments WHERE id = ? AND rfp_id = ?;",
        (comment_id, rfp_id),
    ).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Comment not found.")

    resolved_by = principal.email if payload.status == "resolved" else ""
    conn.execute(
        "UPDATE rfp_comments SET status = ?, resolved_by = ? WHERE id = ? AND rfp_id = ?;",
        (payload.status, resolved_by, comment_id, rfp_id),
    )
    conn.commit()
    record_audit_event(conn, principal, "rfp.comment_status", "rfp", str(rfp_id), f"Comment #{comment_id}: {existing['status']} → {payload.status}")
    row = conn.execute("SELECT * FROM rfp_comments WHERE id = ?;", (comment_id,)).fetchone()
    return dict(row)


@router.delete("/rfps/{rfp_id}/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_review_comment(
    rfp_id: int,
    comment_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    _ensure_rfp(conn, rfp_id)
    existing = conn.execute(
        "SELECT * FROM rfp_comments WHERE id = ? AND rfp_id = ?;",
        (comment_id, rfp_id),
    ).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Comment not found.")
    if principal.role == "viewer" and existing["author_email"] != principal.email:
        raise HTTPException(status_code=403, detail="You can only delete your own comments.")
    conn.execute("DELETE FROM rfp_comments WHERE id = ? AND rfp_id = ?;", (comment_id, rfp_id))
    conn.commit()
    record_audit_event(conn, principal, "rfp.comment_delete", "rfp", str(rfp_id), f"Deleted comment #{comment_id}")


# ---------------------------------------------------------------------------
# 2. Final Approval Workflow (viewers/reviewers CAN approve & request changes)
# ---------------------------------------------------------------------------

@router.post("/rfps/{rfp_id}/approval")
def set_rfp_approval(
    rfp_id: int,
    payload: ApprovalUpdate,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    _ensure_rfp(conn, rfp_id)
    # Regular editors can submit for review or return to draft;
    # final sign-off / changes requested belongs to reviewers (viewer), brand_lead, or admin.
    if payload.approval_status in ("approved", "changes_requested") and principal.role == "editor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Submit the proposal for review; a reviewer, brand/commercial lead, or admin must record final approval.",
        )

    # Nobody can edit the bid between the checks below and the update.
    conn.commit()
    conn.execute("BEGIN IMMEDIATE;")
    rfp = _ensure_rfp(conn, rfp_id)

    # Multi-user segregation of duties: block ANY contributor (including 2-step edits) from approving
    if (
        payload.approval_status == "approved"
        and get_auth_mode() != "disabled"
        and os.environ.get("ALLOW_SELF_APPROVAL") != "1"
    ):
        last_editor = (rfp["last_edited_by"] or "").strip().lower() if "last_edited_by" in rfp.keys() else ""
        contribs = set()
        if "contributors_json" in rfp.keys() and rfp["contributors_json"]:
            try:
                contribs = {str(e).strip().lower() for e in json.loads(rfp["contributors_json"])}
            except Exception:
                contribs = set()
        if last_editor:
            contribs.add(last_editor)
        if contribs & {principal.email.lower(), principal.identity.lower()}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Segregation of duties: another reviewer, brand lead, or admin must approve changes you contributed to.",
            )

    if payload.approval_status == "approved":
        if not payload.content_version:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Reload the bid before approving it, so the approval covers the version you read.",
            )
        if payload.content_version != bid_content_version(conn, rfp_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This bid changed after you opened it. Check the latest version, then approve.",
            )

    approved_by = principal.email if payload.approval_status == "approved" else ""
    approved_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) if payload.approval_status == "approved" else ""
    notes = (payload.approval_notes or "").strip()

    conn.execute(
        """
        UPDATE rfps
        SET approval_status = ?, approved_by = ?, approved_at = ?, approval_notes = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?;
        """,
        (payload.approval_status, approved_by, approved_at, notes, rfp_id),
    )
    conn.commit()
    record_audit_event(
        conn,
        principal,
        "rfp.approval",
        "rfp",
        str(rfp_id),
        f"Approval set to '{payload.approval_status}'" + (f": {notes}" if notes else ""),
    )
    return {
        "rfp_id": rfp_id,
        "approval_status": payload.approval_status,
        "approved_by": approved_by,
        "approved_at": approved_at,
        "approval_notes": notes,
    }


# ---------------------------------------------------------------------------
# 3. Case-by-Case RFP Pricing & Discount Builder
# ---------------------------------------------------------------------------

def _editors_can_see_margin(conn: sqlite3.Connection) -> bool:
    s_row = conn.execute("SELECT COALESCE(editors_see_margin, 1) FROM settings WHERE id = 1;").fetchone()
    return bool(s_row[0]) if s_row else True


def principal_can_see_margin(conn: sqlite3.Connection, principal: Principal) -> bool:
    """Whether this caller may see internal cost rates, margins and internal pricing notes."""
    if principal.role == "viewer":
        return False
    if principal.role == "editor":
        return _editors_can_see_margin(conn)
    return True


def _redact_pricing_for_principal(conn: sqlite3.Connection, principal: Principal, result: Dict[str, Any]) -> Dict[str, Any]:
    """Strip internal cost and margin data before pricing leaves the server.

    Every endpoint that returns pricing to a client must pass it through here.
    The margin-floor flag and costing counters are cleared too: with sell prices
    under the caller's control they act as an oracle for the hidden cost rates.
    Server-side gating keeps using the unredacted compute_rfp_pricing() result.
    """
    redact_margins = not principal_can_see_margin(conn, principal)
    result["margin_redacted"] = redact_margins
    if redact_margins:
        result["discount_internal_note"] = ""
        for ln in result["lines"]:
            ln["cost_rate"] = None
            ln["internal_note"] = ""
        totals = result["totals"]
        totals["total_cost"] = None
        totals["gross_margin_gbp"] = None
        totals["gross_margin_pct"] = None
        totals["below_margin_floor"] = False
        totals["has_cost_data"] = False
        totals["margin_complete"] = None
        totals["costed_lines_count"] = None
    return result


@router.get("/rfps/{rfp_id}/pricing")
def get_rfp_pricing_builder(
    rfp_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    """Strictly read-only fetch of case-by-case RFP pricing & totals."""
    rfp = _ensure_rfp(conn, rfp_id)
    result = compute_rfp_pricing(conn, rfp)
    candidates = conn.execute(
        """
        SELECT COUNT(*) FROM price_items p
        JOIN rfp_services rs ON rs.service_id = p.service_id
        WHERE rs.rfp_id = ?;
        """,
        (rfp_id,),
    ).fetchone()[0]
    result["master_candidates_count"] = int(candidates)
    return _redact_pricing_for_principal(conn, principal, result)


@router.post("/rfps/{rfp_id}/pricing/sync-master")
def sync_rfp_pricing_from_master(
    rfp_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    rfp = _ensure_rfp(conn, rfp_id)
    inserted = _seed_price_lines_from_master(conn, rfp_id)
    if inserted:
        _reset_approval_if_approved(conn, rfp_id, principal, "Master pricing lines synced after approval")
        record_audit_event(conn, principal, "rfp.pricing_sync_master", "rfp", str(rfp_id), f"Synced {inserted} master rate lines")
    result = _redact_pricing_for_principal(conn, principal, compute_rfp_pricing(conn, _ensure_rfp(conn, rfp_id)))
    result["inserted"] = inserted
    return result


@router.post("/rfps/{rfp_id}/pricing/lines", status_code=status.HTTP_201_CREATED)
def add_rfp_price_line(
    rfp_id: int,
    payload: RFPPriceLineCreate,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    rfp = _ensure_rfp(conn, rfp_id)
    if principal.role == "editor" and payload.cost_rate is not None and not _editors_can_see_margin(conn):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Internal cost rates are restricted to administrators and brand/commercial leads.",
        )
    max_order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM rfp_price_lines WHERE rfp_id = ?;",
        (rfp_id,),
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO rfp_price_lines
            (rfp_id, price_item_id, description, unit, master_amount, override_amount, cost_rate, vat_rate, quantity, line_discount_pct, discount_reason, internal_note, included, sort_order)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            rfp_id,
            payload.price_item_id,
            payload.description.strip(),
            payload.unit,
            payload.master_amount,
            payload.override_amount,
            payload.cost_rate,
            (payload.vat_rate or "").strip(),
            payload.quantity,
            payload.line_discount_pct,
            (payload.discount_reason or "").strip(),
            (payload.internal_note or "").strip(),
            1 if payload.included else 0,
            max_order + 1,
        ),
    )
    _reset_approval_if_approved(conn, rfp_id, principal, "Pricing line added after approval")
    record_audit_event(conn, principal, "rfp.pricing_line_add", "rfp", str(rfp_id), payload.description.strip())
    return _redact_pricing_for_principal(conn, principal, compute_rfp_pricing(conn, _ensure_rfp(conn, rfp_id)))


@router.put("/rfps/{rfp_id}/pricing/lines/{line_id}")
def update_rfp_price_line(
    rfp_id: int,
    line_id: int,
    payload: RFPPriceLineUpdate,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    rfp = _ensure_rfp(conn, rfp_id)
    existing = conn.execute(
        "SELECT * FROM rfp_price_lines WHERE id = ? AND rfp_id = ?;",
        (line_id, rfp_id),
    ).fetchone()
    if not existing:
        raise HTTPException(status_code=404, detail="Pricing line not found for this RFP.")

    data = payload.model_dump(exclude_unset=True)
    clear_override = data.pop("clear_override", False)
    clear_cost_rate = data.pop("clear_cost_rate", False)
    if principal.role == "editor" and (clear_cost_rate or "cost_rate" in data) and not _editors_can_see_margin(conn):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Internal cost rates are restricted to administrators and brand/commercial leads.",
        )
    if not principal_can_see_margin(conn, principal):
        # Redacted callers receive line notes blank; don't let them overwrite a hidden note.
        data.pop("internal_note", None)
    updates = []
    values = []

    if clear_override:
        updates.append("override_amount = NULL")
    elif "override_amount" in data:
        updates.append("override_amount = ?")
        values.append(data["override_amount"])

    if clear_cost_rate:
        updates.append("cost_rate = NULL")
    elif "cost_rate" in data:
        updates.append("cost_rate = ?")
        values.append(data["cost_rate"])

    for col in ("description", "unit", "vat_rate", "quantity", "line_discount_pct", "discount_reason", "internal_note"):
        if col in data:
            updates.append(f"{col} = ?")
            values.append(data[col])

    if "included" in data and data["included"] is not None:
        updates.append("included = ?")
        values.append(1 if data["included"] else 0)

    if updates:
        values.extend([line_id, rfp_id])
        conn.execute(
            f"UPDATE rfp_price_lines SET {', '.join(updates)} WHERE id = ? AND rfp_id = ?;",
            values,
        )
        _reset_approval_if_approved(conn, rfp_id, principal, f"Pricing line #{line_id} edited after approval")
        diffs = []
        for col in ("override_amount", "cost_rate", "quantity", "line_discount_pct", "vat_rate", "included"):
            if col in data or (col == "override_amount" and clear_override) or (col == "cost_rate" and clear_cost_rate):
                old_v = existing[col] if col in existing.keys() else None
                new_v = None if (col == "override_amount" and clear_override) or (col == "cost_rate" and clear_cost_rate) else data.get(col)
                if str(old_v) != str(new_v):
                    diffs.append(f"{col}: {old_v} → {new_v}")
        record_audit_event(
            conn,
            principal,
            "rfp.pricing_override",
            "rfp",
            str(rfp_id),
            f"Line #{line_id} ({existing['description']}): " + ("; ".join(diffs) if diffs else "updated"),
        )

    return _redact_pricing_for_principal(conn, principal, compute_rfp_pricing(conn, _ensure_rfp(conn, rfp_id)))


@router.delete("/rfps/{rfp_id}/pricing/lines/{line_id}")
def delete_rfp_price_line(
    rfp_id: int,
    line_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    rfp = _ensure_rfp(conn, rfp_id)
    cur = conn.execute(
        "DELETE FROM rfp_price_lines WHERE id = ? AND rfp_id = ?;",
        (line_id, rfp_id),
    )
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Pricing line not found.")
    _reset_approval_if_approved(conn, rfp_id, principal, f"Pricing line #{line_id} removed after approval")
    record_audit_event(conn, principal, "rfp.pricing_line_delete", "rfp", str(rfp_id), f"Removed line #{line_id}")
    return _redact_pricing_for_principal(conn, principal, compute_rfp_pricing(conn, _ensure_rfp(conn, rfp_id)))


@router.put("/rfps/{rfp_id}/pricing/settings")
def update_rfp_pricing_settings(
    rfp_id: int,
    payload: RFPPricingSettingsUpdate,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    rfp = _ensure_rfp(conn, rfp_id)
    data = payload.model_dump(exclude_unset=True)
    if not principal_can_see_margin(conn, principal):
        # The note is redacted for this caller (they receive it blank), so a write from
        # them would silently wipe a note they cannot see. Keep the stored note.
        data.pop("discount_internal_note", None)
    eff_type = data.get("discount_type", rfp["discount_type"] if "discount_type" in rfp.keys() else "none")
    eff_val = data.get("discount_value", rfp["discount_value"] if "discount_value" in rfp.keys() else 0)
    if eff_type == "percent" and eff_val is not None and float(eff_val) > 100.0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Percentage discount cannot exceed 100%.",
        )
    if data:
        clauses = [f"{k} = ?" for k in data]
        conn.execute(
            f"UPDATE rfps SET {', '.join(clauses)}, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
            list(data.values()) + [rfp_id],
        )
        _reset_approval_if_approved(conn, rfp_id, principal, "Discount or VAT settings changed after approval")
        diffs = [f"{k}: {rfp[k] if k in rfp.keys() else None} → {v}" for k, v in sorted(data.items()) if str(rfp[k] if k in rfp.keys() else None) != str(v)]
        record_audit_event(
            conn,
            principal,
            "rfp.pricing_settings",
            "rfp",
            str(rfp_id),
            "; ".join(diffs) or f"Discount/VAT updated: {', '.join(sorted(data.keys()))}",
        )
    updated_rfp = _ensure_rfp(conn, rfp_id)
    return _redact_pricing_for_principal(conn, principal, compute_rfp_pricing(conn, updated_rfp))


@router.post("/rfps/{rfp_id}/pricing/apply-to-section")
def apply_pricing_table_to_section(
    rfp_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    """Deterministically write the exact commercial schedule into the RFP's pricing section."""
    rfp = _ensure_rfp(conn, rfp_id)
    pricing = compute_rfp_pricing(conn, rfp)
    md = _render_commercial_markdown(pricing)

    sec = conn.execute(
        "SELECT id FROM rfp_sections WHERE rfp_id = ? AND classification = 'pricing' ORDER BY sort_order ASC, id ASC LIMIT 1;",
        (rfp_id,),
    ).fetchone()
    if sec:
        section_id = sec["id"]
        conn.execute(
            "UPDATE rfp_sections SET draft_content = ?, draft_engine = '', draft_model = '', final_content = ?, status = 'drafted' WHERE id = ? AND rfp_id = ?;",
            (md, md, section_id, rfp_id),
        )
    else:
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) FROM rfp_sections WHERE rfp_id = ?;",
            (rfp_id,),
        ).fetchone()[0]
        cur = conn.execute(
            """
            INSERT INTO rfp_sections (rfp_id, heading, original_text, classification, draft_content, final_content, status, sort_order)
            VALUES (?, 'Commercial Quotation & Pricing Schedule', 'Provide commercial pricing schedule.', 'pricing', ?, ?, 'drafted', ?);
            """,
            (rfp_id, md, md, max_order + 1),
        )
        section_id = cur.lastrowid

    _reset_approval_if_approved(conn, rfp_id, principal, "Pricing schedule written to section after approval")
    record_audit_event(
        conn,
        principal,
        "rfp.pricing_apply",
        "rfp",
        str(rfp_id),
        f"Applied deterministic schedule (net £{pricing['totals']['net_ex_vat']:,.2f}) to section #{section_id}",
    )
    client_totals = _redact_pricing_for_principal(conn, principal, pricing)["totals"]
    return {"section_id": section_id, "markdown": md, "totals": client_totals}


# ---------------------------------------------------------------------------
# 4. Closed-Loop Win/Loss Archive to Knowledge Base
# ---------------------------------------------------------------------------

@router.post("/rfps/{rfp_id}/archive-to-kb", status_code=status.HTTP_201_CREATED)
def archive_rfp_to_kb(
    rfp_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    rfp = _ensure_rfp(conn, rfp_id)
    if "local_only" in rfp.keys() and rfp["local_only"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This RFP is locked to local models only; archiving into the shared Knowledge Base/RAG index is blocked.",
        )
    sections = conn.execute(
        "SELECT heading, draft_content, final_content FROM rfp_sections WHERE rfp_id = ? ORDER BY sort_order ASC, id ASC;",
        (rfp_id,),
    ).fetchall()

    parts = []
    for s in sections:
        body = (s["final_content"] or s["draft_content"] or "").strip()
        if body:
            parts.append(f"## {s['heading']}\n{body}")
    if rfp["outcome_feedback"]:
        parts.append(f"## Outcome Feedback\n{rfp['outcome_feedback'].strip()}")

    if not parts:
        raise HTTPException(status_code=400, detail="RFP has no drafted content or outcome feedback to archive.")

    outcome = rfp["status"] if rfp["status"] in ("won", "lost") else "n/a"
    title = f"Proposal: {rfp['client_name']} ({outcome.upper() if outcome != 'n/a' else 'Archived'})"
    if rfp["learning_note"] if "learning_note" in rfp.keys() else "":
        parts.append(f"## Key Lesson\n{rfp['learning_note'].strip()}")
    content = "\n\n".join(parts)
    excl = int(rfp["exclude_from_learning"] or 0) if "exclude_from_learning" in rfp.keys() else 0

    cur = conn.execute(
        "INSERT INTO kb_documents (type, title, content, outcome, exclude_from_learning, source_rfp_id) VALUES ('past_proposal', ?, ?, ?, ?, ?);",
        (title, content, outcome, excl, rfp_id),
    )
    doc_id = cur.lastrowid

    svc_rows = conn.execute("SELECT service_id FROM rfp_services WHERE rfp_id = ?;", (rfp_id,)).fetchall()
    for sr in svc_rows:
        conn.execute(
            "INSERT OR IGNORE INTO kb_document_services (kb_document_id, service_id) VALUES (?, ?);",
            (doc_id, sr["service_id"]),
        )
    conn.commit()
    sync_vector_store_from_db(conn)
    record_audit_event(conn, principal, "rfp.archive_to_kb", "kb_document", str(doc_id), f"Archived RFP #{rfp_id} ({outcome})")
    return {"kb_document_id": doc_id, "title": title, "outcome": outcome}


# ---------------------------------------------------------------------------
# 5. Client-Ready Word (.docx) Export
# ---------------------------------------------------------------------------

@router.get("/rfps/{rfp_id}/export/docx")
def export_rfp_docx(
    rfp_id: int,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    enforce_endpoint_rate_limit(conn, principal, "export_docx", "EXPORT_RATE_LIMIT_PER_MIN", 30)
    rfp = _ensure_rfp(conn, rfp_id)
    _enforce_export_gate(conn, rfp, draft_watermark=False, strip_markers=False)
    sections = conn.execute(
        "SELECT * FROM rfp_sections WHERE rfp_id = ? ORDER BY sort_order ASC, id ASC;",
        (rfp_id,),
    ).fetchall()
    svc_rows = conn.execute(
        """
        SELECT s.name FROM services s
        JOIN rfp_services rs ON rs.service_id = s.id
        WHERE rs.rfp_id = ?
        ORDER BY s.name ASC;
        """,
        (rfp_id,),
    ).fetchall()
    settings_row = conn.execute("SELECT * FROM settings WHERE id = 1;").fetchone()
    settings_dict = dict(settings_row) if settings_row else {}

    docx_bytes = build_rfp_docx_bytes(
        rfp_row=rfp,
        sections=sections,
        settings_row=settings_dict,
        services_names=[r["name"] for r in svc_rows],
    )
    pricing_snap = compute_rfp_pricing(conn, rfp)["totals"]
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "-", (rfp["client_name"] or "proposal").strip()).strip("-").lower() or "proposal"
    record_audit_event(conn, principal, "rfp.export_docx", "rfp", str(rfp_id), f"Exported {safe_name}.docx (net=£{pricing_snap['net_ex_vat']:,.2f}, total=£{pricing_snap['total_inc_vat']:,.2f})")
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}-proposal.docx"'},
    )


# ---------------------------------------------------------------------------
# 6. Client-Ready Branded PDF Export
# ---------------------------------------------------------------------------

@router.get("/rfps/{rfp_id}/export/pdf")
def export_rfp_pdf(
    rfp_id: int,
    draft_watermark: bool = False,
    strip_markers: bool = False,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    enforce_endpoint_rate_limit(conn, principal, "export_pdf", "EXPORT_RATE_LIMIT_PER_MIN", 30)
    rfp = _ensure_rfp(conn, rfp_id)
    _enforce_export_gate(conn, rfp, draft_watermark=draft_watermark, strip_markers=strip_markers)
    sections = conn.execute(
        "SELECT * FROM rfp_sections WHERE rfp_id = ? ORDER BY sort_order ASC, id ASC;",
        (rfp_id,),
    ).fetchall()
    svc_rows = conn.execute(
        """
        SELECT s.name FROM services s
        JOIN rfp_services rs ON rs.service_id = s.id
        WHERE rs.rfp_id = ?
        ORDER BY s.name ASC;
        """,
        (rfp_id,),
    ).fetchall()
    settings_row = conn.execute("SELECT * FROM settings WHERE id = 1;").fetchone()
    settings_dict = dict(settings_row) if settings_row else {}

    pdf_bytes = build_rfp_pdf_bytes(
        rfp_row=rfp,
        sections=sections,
        settings_row=settings_dict,
        services_names=[r["name"] for r in svc_rows],
        draft_watermark=draft_watermark,
        strip_markers=strip_markers,
    )
    pricing_snap = compute_rfp_pricing(conn, rfp)
    pt = pricing_snap["totals"]
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "-", (rfp["client_name"] or "proposal").strip()).strip("-").lower() or "proposal"
    record_audit_event(
        conn,
        principal,
        "rfp.export_pdf",
        "rfp",
        str(rfp_id),
        f"Exported {safe_name}-proposal.pdf (draft_watermark={draft_watermark}, strip_markers={strip_markers}, vat={pricing_snap['vat_mode']}, net=£{pt['net_ex_vat']:,.2f}, total=£{pt['total_inc_vat']:,.2f})",
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}-proposal.pdf"'},
    )


# ---------------------------------------------------------------------------
# 7. AI Brief Compliance Assessment ("Red Team Review")
# ---------------------------------------------------------------------------

@router.get("/rfps/{rfp_id}/assessment")
def get_rfp_assessment(
    rfp_id: int,
    conn: sqlite3.Connection = Depends(get_db),
):
    rfp = _ensure_rfp(conn, rfp_id)
    info = get_assessment_engine_info(conn, local_only=bool(rfp["local_only"]))
    return {
        "assessment": get_latest_assessment(conn, rfp_id),
        "engine_info": info,
    }


@router.post("/rfps/{rfp_id}/assess")
def run_rfp_assessment(
    rfp_id: int,
    response: Response,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    rfp = _ensure_rfp(conn, rfp_id)
    enforce_ai_rate_limit(conn, principal, "assess")
    if rfp["local_only"]:
        eng, _, _ = resolve_engine("generation", conn=conn)
        if eng not in ("local", "mock"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This RFP is locked to local models only; cloud provider '{eng}' is blocked.",
            )

    try:
        report, meta = assess_rfp_against_brief(conn, rfp_id)
    except LLMProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{exc.provider} request failed for model '{exc.model}': {exc.detail}. "
            "Check the API key and model in Settings, or select the mock engine.",
        ) from exc

    response.headers["X-LLM-Engine"] = meta.get("engine", "mock")
    response.headers["X-LLM-Model"] = meta.get("model", "")
    if meta.get("fallback_from"):
        response.headers["X-LLM-Fallback-From"] = meta["fallback_from"]

    score_label = f"{report['overall_score']}/100" if report.get("overall_score") is not None else "structural only"
    record_audit_event(
        conn,
        principal,
        "rfp.assess",
        "rfp",
        str(rfp_id),
        f"Brief assessment: {score_label} ({report['verdict']}) via {report['engine']}",
    )
    return report


# ---------------------------------------------------------------------------
# 8. Export Readiness Checks (PDF, .docx, Google Docs, & Approval guardrails)
# ---------------------------------------------------------------------------

@router.get("/rfps/{rfp_id}/export/readiness")
def get_export_readiness(
    rfp_id: int,
    conn: sqlite3.Connection = Depends(get_db),
):
    rfp = _ensure_rfp(conn, rfp_id)
    open_q_count = conn.execute(
        "SELECT COUNT(*) FROM open_questions WHERE rfp_id = ? AND status = 'open';",
        (rfp_id,),
    ).fetchone()[0]
    open_c_count = conn.execute(
        "SELECT COUNT(*) FROM rfp_comments WHERE rfp_id = ? AND status = 'open';",
        (rfp_id,),
    ).fetchone()[0]

    # Count inline [MORE INFO REQUIRED] markers and check ALL pricing sections
    sec_rows = conn.execute(
        "SELECT classification, draft_content, draft_engine, final_content FROM rfp_sections WHERE rfp_id = ?;",
        (rfp_id,),
    ).fetchall()
    marker_count = 0
    sample_text_count = 0
    pricing_texts = []
    for sr in sec_rows:
        # Sample text still in use. Pricing is left out because its figures come from the rate card.
        if (
            sr["draft_engine"] == "mock"
            and (sr["classification"] or "") != "pricing"
            and sr["draft_content"]
            and sr["final_content"] in (None, "", sr["draft_content"])
        ):
            sample_text_count += 1
        txt = (sr["final_content"] or sr["draft_content"] or "")
        marker_count += len(re.findall(r"\[MORE INFO REQUIRED:\s*[^\]]+\]", txt))
        if (sr["classification"] or "").lower() == "pricing":
            pricing_texts.append(txt)

    # Detect stale pricing vs Pricing Builder totals (checks every pricing section & mixed VAT overrides)
    pricing_out_of_sync = False
    pricing = compute_rfp_pricing(conn, rfp)
    included_lines = [ln for ln in pricing["lines"] if ln["included"]]
    if included_lines:
        expected_md = _render_commercial_markdown(pricing).strip()
        vb = pricing["totals"].get("vat_breakdown") or {}
        total_key = (
            f"£{pricing['totals']['total_inc_vat']:,.2f}"
            if (pricing["vat_mode"] == "uk_20" or vb.get("has_line_vat_overrides"))
            else f"£{pricing['totals']['net_ex_vat']:,.2f}"
        )
        net_key = f"£{pricing['totals']['net_ex_vat']:,.2f}"
        if not pricing_texts:
            pricing_out_of_sync = True
        else:
            for p_txt in pricing_texts:
                if not p_txt.strip() or (p_txt.strip() != expected_md and (total_key not in p_txt or (vb.get("has_line_vat_overrides") and net_key not in p_txt))):
                    pricing_out_of_sync = True
                    break

    # Surface expired KB accreditations (linked to RFP's services or general boilerplate)
    today_iso = time.strftime("%Y-%m-%d", time.gmtime())
    exp_rows = conn.execute(
        "SELECT id, title, accreditation_expiry FROM kb_documents WHERE COALESCE(accreditation_expiry, '') != '' AND accreditation_expiry < ?;",
        (today_iso,),
    ).fetchall()
    expired_accreditations = [
        {"id": int(er["id"]), "title": er["title"], "expiry": er["accreditation_expiry"]}
        for er in exp_rows
    ]

    approval_status = (rfp["approval_status"] or "draft") if "approval_status" in rfp.keys() else "draft"
    needs_discount_approval = bool(
        (pricing["totals"]["needs_approval"] or pricing["totals"].get("high_value_approval") or pricing["totals"].get("below_margin_floor"))
        and approval_status != "approved"
    )
    return {
        "open_gaps_count": max(int(open_q_count), int(marker_count)),
        "open_questions_count": int(open_q_count),
        "marker_count": int(marker_count),
        "open_comments_count": int(open_c_count),
        "pricing_out_of_sync": pricing_out_of_sync,
        "expired_accreditations": expired_accreditations,
        "pricing_expected_net": pricing["totals"]["net_ex_vat"],
        "pricing_expected_total": pricing["totals"]["total_inc_vat"],
        "vat_mode": pricing["vat_mode"],
        "effective_discount_pct": pricing["totals"]["effective_discount_pct"],
        "needs_discount_approval": needs_discount_approval,
        "approval_status": approval_status,
        "approval_required_for_export": _export_needs_approval(conn),
        "sample_text_count": sample_text_count,
    }


# ---------------------------------------------------------------------------
# 9. Self-Improving Bid Learnings & TOV Exemplars
# ---------------------------------------------------------------------------

@router.get("/rfps/{rfp_id}/learnings")
def get_rfp_learnings(
    rfp_id: int,
    conn: sqlite3.Connection = Depends(get_db),
):
    _ensure_rfp(conn, rfp_id)
    svc_ids = [
        int(r["service_id"])
        for r in conn.execute("SELECT service_id FROM rfp_services WHERE rfp_id = ?;", (rfp_id,)).fetchall()
    ]
    learnings, suppressed_noise = get_applicable_learnings(conn, rfp_id=rfp_id, service_ids=svc_ids, limit=5)
    exemplars = get_won_tov_exemplars(conn, service_ids=svc_ids, limit=2)
    return {
        "learnings": learnings,
        "suppressed_noise_count": suppressed_noise,
        "tov_exemplars": exemplars,
    }


@router.get("/learning/overview")
def get_learning_overview(conn: sqlite3.Connection = Depends(get_db)):
    won_docs = conn.execute(
        """
        SELECT id, title, outcome, COALESCE(exclude_from_learning, 0) AS exclude_from_learning, created_at
        FROM kb_documents
        WHERE type = 'past_proposal' AND outcome = 'won'
        ORDER BY id DESC;
        """
    ).fetchall()
    decided_rfps = conn.execute(
        """
        SELECT id, client_name, status, outcome_feedback,
               COALESCE(feedback_category, '') AS feedback_category,
               COALESCE(learning_note, '') AS learning_note,
               COALESCE(exclude_from_learning, 0) AS exclude_from_learning,
               updated_at
        FROM rfps
        WHERE status IN ('won', 'lost')
        ORDER BY id DESC;
        """
    ).fetchall()
    return {
        "won_exemplars": [
            {
                "id": int(r["id"]),
                "title": r["title"],
                "outcome": r["outcome"],
                "exclude_from_learning": bool(r["exclude_from_learning"]),
                "created_at": r["created_at"],
            }
            for r in won_docs
        ],
        "decided_rfps": [
            {
                "id": int(r["id"]),
                "client_name": r["client_name"],
                "status": r["status"],
                "outcome_feedback": r["outcome_feedback"] or "",
                "feedback_category": r["feedback_category"] or "",
                "category_label": FEEDBACK_CATEGORY_LABELS.get(r["feedback_category"] or "", "Auto / unset"),
                "learning_note": r["learning_note"] or "",
                "exclude_from_learning": bool(r["exclude_from_learning"]),
                "updated_at": r["updated_at"],
            }
            for r in decided_rfps
        ],
    }


# ---------------------------------------------------------------------------
# 10. Strictly Read-Only CRM Lookup (GET only — zero writes to external CRMs)
# ---------------------------------------------------------------------------

@router.get("/crm/providers")
def get_crm_providers(conn: sqlite3.Connection = Depends(get_db)):
    from app.services.crm import list_crm_providers
    return {"providers": list_crm_providers(conn)}


@router.get("/crm/deals/{provider}/{external_id}")
def read_crm_deal(
    provider: str,
    external_id: str,
    dry_run: bool = False,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(require_roles("admin", "brand_lead", "editor")),
):
    from app.services.crm import fetch_crm_deal

    enforce_endpoint_rate_limit(conn, principal, f"crm_read:{provider.lower()}", "CRM_RATE_LIMIT_PER_MIN", 30)
    try:
        res = fetch_crm_deal(conn, provider, external_id, dry_run=dry_run)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record_audit_event(
        conn,
        principal,
        f"crm.read_{provider.lower()}",
        "crm",
        external_id,
        f"Read-only GET {provider} ({res.get('mode') or 'error'}): ok={res.get('ok')}",
    )
    return res


@router.post("/rfps/{rfp_id}/sync-hubspot")
@router.post("/rfps/{rfp_id}/sync-salesforce")
@router.post("/rfps/{rfp_id}/sync-crm")
def disabled_crm_write_endpoints(rfp_id: int):
    raise HTTPException(
        status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
        detail="CRM integrations are strictly read-only (HTTP GET only). Outbound writes to CRMs are disabled.",
    )
