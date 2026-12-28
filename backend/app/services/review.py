"""Fingerprint of the bid a reviewer signs off."""

import hashlib
import json
import sqlite3

# Only values every role can read. Hashing a hidden field (cost rates, internal notes) would let
# someone who can't see it test guesses against the fingerprint.
_BID_FIELDS = (
    "client_name, value, date_submitted, deadline, budget_type, budget_notes, raw_details, "
    "discount_type, discount_value, discount_reason, vat_mode, local_only"
)
_SECTION_FIELDS = "id, heading, original_text, classification, word_limit, sort_order, draft_content, final_content"
_LINE_FIELDS = (
    "id, description, unit, master_amount, override_amount, vat_rate, quantity, line_discount_pct, discount_reason, included, sort_order"
)


def bid_content_version(conn: sqlite3.Connection, rfp_id: int) -> str:
    """Return a value that changes whenever the bid's details, sections, services or prices change."""
    parts = [
        [tuple(row) for row in conn.execute(sql, (rfp_id,)).fetchall()]
        for sql in (
            f"SELECT {_BID_FIELDS} FROM rfps WHERE id = ?;",
            "SELECT service_id FROM rfp_services WHERE rfp_id = ? ORDER BY service_id;",
            f"SELECT {_SECTION_FIELDS} FROM rfp_sections WHERE rfp_id = ? ORDER BY id;",
            f"SELECT {_LINE_FIELDS} FROM rfp_price_lines WHERE rfp_id = ? ORDER BY id;",
        )
    ]
    return hashlib.sha256(json.dumps(parts, default=str).encode("utf-8")).hexdigest()
