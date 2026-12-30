"""FastAPI router for Knowledge Base & RAG Ingestion (F11, F12, F13)."""

import email
from email import policy
import sqlite3
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from starlette.concurrency import run_in_threadpool

from app.database import get_db
from app.schemas import (
    KBDocumentCreate,
    KBDocumentUpdate,
    KBDocumentResponse,
)
from app.services.auth import Principal, enforce_endpoint_rate_limit, get_current_principal, record_audit_event

from app.services.vector_store import get_vector_store, kb_document_is_prompt_eligible, sync_vector_store_from_db

router = APIRouter(prefix="/kb", tags=["Knowledge Base"])


@router.post("/seed", status_code=status.HTTP_201_CREATED)
def seed_kb_documents(conn: sqlite3.Connection = Depends(get_db)):
    """Insert the sample knowledge base documents (idempotent — existing IDs are skipped).

    Provides a one-click way to populate an empty workspace so retrieval, outcome
    biasing and provenance can be demonstrated immediately.
    """
    from app.models import seed_sample_documents

    before = conn.execute("SELECT COUNT(*) FROM kb_documents;").fetchone()[0]
    seed_sample_documents(conn)
    conn.commit()
    sync_vector_store_from_db(conn)
    after = conn.execute("SELECT COUNT(*) FROM kb_documents;").fetchone()[0]
    return {"inserted": after - before, "total": after}


def _read_form(content_type: str, body: bytes):
    """The fields, file name, file and service ids of a multipart upload."""
    header_bytes = f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
    msg = email.message_from_bytes(header_bytes + body, policy=policy.default)

    fields = {}
    filename = ""
    file_bytes = b""
    service_ids: List[int] = []
    for part in msg.iter_parts():
        fn = part.get_filename()
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True) or b""
        if fn:
            filename = fn
            file_bytes = payload
        elif name in ("service_ids", "services"):
            val = payload.decode("utf-8", errors="replace").strip()
            if val.isdigit():
                service_ids.append(int(val))
        elif name:
            fields[name] = payload.decode("utf-8", errors="replace").strip()
    return fields, filename, file_bytes, service_ids


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_kb_document(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    principal: Principal = Depends(get_current_principal),
):
    """Upload a .pdf, .docx, .txt, or .md file directly into the Knowledge Base."""
    enforce_endpoint_rate_limit(conn, principal, "upload_kb", "UPLOAD_RATE_LIMIT_PER_MIN", 20)
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" not in content_type:
        raise HTTPException(status_code=400, detail="Expected multipart/form-data upload.")

    max_bytes = 25 * 1024 * 1024
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > max_bytes:
        raise HTTPException(status_code=413, detail="Upload exceeds maximum allowed size (25 MB).")
    body = await request.body()
    if len(body) > max_bytes:
        raise HTTPException(status_code=413, detail="Upload exceeds maximum allowed size (25 MB).")

    # Reading the form and the file happen off the main loop, so nobody else waits for them.
    fields, filename, file_bytes, service_ids = await run_in_threadpool(_read_form, content_type, body)

    if not filename or not file_bytes:
        raise HTTPException(status_code=400, detail="A document file is required.")

    lower_fn = filename.lower()
    from app.services.ingestion import ReaderBusy, read_document_text
    try:
        if lower_fn.endswith(".pdf"):
            text = await run_in_threadpool(read_document_text, file_bytes, "pdf")
        elif lower_fn.endswith(".docx"):
            text = await run_in_threadpool(read_document_text, file_bytes, "docx")
        elif lower_fn.endswith((".txt", ".md", ".markdown")):
            text = file_bytes.decode("utf-8", errors="replace").strip()
        else:
            raise HTTPException(status_code=400, detail="Supported formats: .pdf, .docx, .txt, .md")
    except ReaderBusy as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "30"})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if not text.strip():
        raise HTTPException(status_code=400, detail="Uploaded file contains no readable text.")

    doc_type = fields.get("type") or "case_study"
    if doc_type not in ALLOWED_KB_TYPES:
        doc_type = "case_study"
    outcome = fields.get("outcome") or ("won" if doc_type == "past_proposal" else "n/a")
    if outcome not in ("won", "lost", "n/a"):
        outcome = "n/a"
    title = (fields.get("title") or filename.rsplit(".", 1)[0].replace("_", " ").replace("-", " ")).strip()

    exclude_flag = 1 if fields.get("exclude_from_learning", "").lower() in ("1", "true", "yes", "on") else 0
    # Anything unclear counts as no: naming a client who said not to can't be undone.
    nameable = str(fields.get("client_nameable", "true")).strip().lower() in ("1", "true", "yes", "on")
    details = {name: fields.get(name, "").strip() for name in ("sector", "key_metrics", "accreditation_expiry")}
    for name, value in details.items():
        limit = next(m.max_length for m in KBDocumentCreate.model_fields[name].metadata if hasattr(m, "max_length"))
        if len(value) > limit:
            raise HTTPException(status_code=422, detail=f"{name.replace('_', ' ')} must be {limit} characters or fewer.")
    cur = conn.execute(
        """
        INSERT INTO kb_documents (type, title, content, outcome, exclude_from_learning, sector, client_nameable, key_metrics, accreditation_expiry)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (doc_type, title, text.strip(), outcome, exclude_flag, details["sector"], int(nameable), details["key_metrics"], details["accreditation_expiry"]),
    )
    doc_id = cur.lastrowid
    for sid in dict.fromkeys(service_ids):
        conn.execute(
            "INSERT OR IGNORE INTO kb_document_services (kb_document_id, service_id) VALUES (?, ?);",
            (doc_id, sid),
        )
    conn.commit()
    sync_vector_store_from_db(conn)
    return {
        "id": doc_id,
        "title": title,
        "type": doc_type,
        "outcome": outcome,
        "exclude_from_learning": bool(exclude_flag),
        "client_nameable": nameable,
        **details,
        "content_length": len(text),
    }


@router.get("", response_model=List[KBDocumentResponse])
def list_or_search_kb(
    query: Optional[str] = Query(None, description="Semantic search query"),
    type: Optional[str] = Query(None, description="Filter by document type"),
    outcome: Optional[str] = Query(None, description="Filter by outcome ('won'|'lost'|'n/a')"),
    service_id: Optional[int] = Query(None, description="Filter by service ID"),
    include_excluded: bool = Query(True, description="Include excluded documents when browsing catalogue (never included in semantic search)"),
    conn: sqlite3.Connection = Depends(get_db),
):
    """List or semantically search Knowledge Base documents with outcome biasing.

    Documents flagged `exclude_from_learning` are strictly excluded from semantic
    search queries and RAG retrieval, while remaining visible in catalogue browsing
    so users can inspect or re-enable them.
    """
    vs = get_vector_store()

    # If no semantic query, browse SQLite directly so excluded docs remain manageable
    if not (query and query.strip()):
        where = ["1=1"]
        args = []
        if type:
            where.append("type = ?")
            args.append(type)
        if outcome:
            where.append("outcome = ?")
            args.append(outcome.lower().strip())
        if not include_excluded:
            where.append("COALESCE(exclude_from_learning, 0) = 0")
        rows = conn.execute(
            f"SELECT * FROM kb_documents WHERE {' AND '.join(where)} ORDER BY id ASC;",
            args,
        ).fetchall()
        enriched = []
        for row in rows:
            doc_id = row["id"]
            s_ids = [
                r[0]
                for r in conn.execute(
                    "SELECT service_id FROM kb_document_services WHERE kb_document_id = ?;",
                    (doc_id,),
                ).fetchall()
            ]
            if service_id is not None and service_id not in s_ids:
                continue
            enriched.append({
                "id": doc_id,
                "title": row["title"],
                "content": row["content"],
                "type": row["type"],
                "outcome": row["outcome"] or "n/a",
                "exclude_from_learning": bool(row["exclude_from_learning"]) if "exclude_from_learning" in row.keys() else False,
                "sector": (row["sector"] or "") if "sector" in row.keys() else "",
                "client_nameable": bool(1 if ("client_nameable" not in row.keys() or row["client_nameable"] is None) else row["client_nameable"]),
                "key_metrics": (row["key_metrics"] or "") if "key_metrics" in row.keys() else "",
                "accreditation_expiry": (row["accreditation_expiry"] or "") if "accreditation_expiry" in row.keys() else "",
                "service_ids": s_ids,
                "services": s_ids,
                "similarity_score": None,
                "created_at": row["created_at"],
            })
        return enriched

    # If vector store is empty, sync from database
    if not vs.fallback.documents:
        sync_vector_store_from_db(conn)

    # Perform search using vector store with dynamic outcome weighting
    cur_st = conn.execute("SELECT weight_won, weight_lost FROM settings WHERE id = 1;")
    st_row = cur_st.fetchone()
    w_won = float(st_row["weight_won"]) if st_row and st_row["weight_won"] is not None else 1.25
    w_lost = float(st_row["weight_lost"]) if st_row and st_row["weight_lost"] is not None else 0.90

    results = vs.search(
        query=query,
        doc_type=type,
        outcome=outcome,
        service_id=service_id,
        limit=100,
        weight_won=w_won,
        weight_lost=w_lost,
    )

    # Enrich with DB fields and defensively skip any excluded row
    enriched = []
    for r in results:
        doc_id = r["id"]
        ex_row = conn.execute("SELECT COALESCE(exclude_from_learning, 0) FROM kb_documents WHERE id = ?;", (doc_id,)).fetchone()
        if ex_row and bool(ex_row[0]):
            continue
        cur_s = conn.execute("SELECT service_id FROM kb_document_services WHERE kb_document_id = ?;", (doc_id,))
        s_ids = [row[0] for row in cur_s.fetchall()]

        doc_data = {
            "id": doc_id,
            "title": r.get("title", ""),
            "content": r.get("content", ""),
            "type": r.get("type", "boilerplate"),
            "outcome": r.get("outcome", "n/a"),
            "exclude_from_learning": False,
            "service_ids": s_ids,
            "services": s_ids,
            "similarity_score": r.get("similarity_score"),
            "created_at": r.get("created_at"),
        }
        enriched.append(doc_data)

    return enriched


ALLOWED_KB_TYPES = ["past_proposal", "case_study", "testimonial", "pitch_deck", "boilerplate"]


@router.post("", response_model=KBDocumentResponse, status_code=status.HTTP_201_CREATED)
def create_kb_document(
    payload: KBDocumentCreate,
    conn: sqlite3.Connection = Depends(get_db),
):
    """Create and index a new Knowledge Base document."""
    if payload.type not in ALLOWED_KB_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid document type. Allowed: {ALLOWED_KB_TYPES}",
        )

    norm_outcome = (payload.outcome or "n/a").lower().strip()
    if norm_outcome not in ["won", "lost", "n/a"]:
        norm_outcome = "n/a"

    excl = 1 if payload.exclude_from_learning else 0
    cn_flag = 1 if payload.client_nameable else 0
    cursor = conn.execute(
        """
        INSERT INTO kb_documents (title, content, type, outcome, exclude_from_learning, sector, client_nameable, key_metrics, accreditation_expiry)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            payload.title,
            payload.content,
            payload.type,
            norm_outcome,
            excl,
            (payload.sector or "").strip(),
            cn_flag,
            (payload.key_metrics or "").strip(),
            (payload.accreditation_expiry or "").strip(),
        ),
    )
    conn.commit()
    new_id = cursor.lastrowid

    # Link services in junction table
    service_ids = payload.service_ids or []
    for sid in service_ids:
        conn.execute(
            """
            INSERT OR IGNORE INTO kb_document_services (kb_document_id, service_id)
            VALUES (?, ?);
            """,
            (new_id, sid),
        )
    conn.commit()

    # Index into vector store only when eligible for learning
    if not excl:
        vs = get_vector_store()
        vs.add_document(
            doc_id=new_id,
            title=payload.title,
            content=payload.content,
            doc_type=payload.type,
            outcome=norm_outcome,
            service_ids=service_ids,
        )

    return {
        "id": new_id,
        "title": payload.title,
        "content": payload.content,
        "type": payload.type,
        "outcome": norm_outcome,
        "exclude_from_learning": bool(excl),
        "sector": (payload.sector or "").strip(),
        "client_nameable": bool(cn_flag),
        "key_metrics": (payload.key_metrics or "").strip(),
        "accreditation_expiry": (payload.accreditation_expiry or "").strip(),
        "service_ids": service_ids,
        "services": service_ids,
    }


@router.get("/{id}", response_model=KBDocumentResponse)
def get_kb_document(
    id: int,
    conn: sqlite3.Connection = Depends(get_db),
):
    """Retrieve single Knowledge Base document by ID."""
    cur = conn.execute("SELECT * FROM kb_documents WHERE id = ?;", (id,))
    doc = cur.fetchone()
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    cur_s = conn.execute("SELECT service_id FROM kb_document_services WHERE kb_document_id = ?;", (id,))
    s_ids = [r[0] for r in cur_s.fetchall()]

    doc_dict = dict(doc)
    doc_dict["exclude_from_learning"] = bool(doc_dict.get("exclude_from_learning", 0))
    doc_dict["sector"] = doc_dict.get("sector") or ""
    doc_dict["client_nameable"] = bool(1 if doc_dict.get("client_nameable") is None else doc_dict.get("client_nameable"))
    doc_dict["key_metrics"] = doc_dict.get("key_metrics") or ""
    doc_dict["accreditation_expiry"] = doc_dict.get("accreditation_expiry") or ""
    doc_dict["service_ids"] = s_ids
    doc_dict["services"] = s_ids
    return doc_dict


@router.put("/{id}", response_model=KBDocumentResponse)
def update_kb_document(
    id: int,
    payload: KBDocumentUpdate,
    conn: sqlite3.Connection = Depends(get_db),
):
    """Update an existing Knowledge Base document."""
    cur = conn.execute("SELECT * FROM kb_documents WHERE id = ?;", (id,))
    existing = cur.fetchone()
    if not existing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    fields = []
    values = []
    if payload.title is not None:
        fields.append("title = ?")
        values.append(payload.title)
    if payload.content is not None:
        fields.append("content = ?")
        values.append(payload.content)
    if payload.type is not None:
        if payload.type not in ALLOWED_KB_TYPES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid document type. Allowed: {ALLOWED_KB_TYPES}",
            )
        fields.append("type = ?")
        values.append(payload.type)
    if payload.outcome is not None:
        norm_outcome = payload.outcome.lower().strip()
        if norm_outcome in ["won", "lost", "n/a"]:
            fields.append("outcome = ?")
            values.append(norm_outcome)
    if payload.exclude_from_learning is not None:
        fields.append("exclude_from_learning = ?")
        values.append(1 if payload.exclude_from_learning else 0)
    if payload.sector is not None:
        fields.append("sector = ?")
        values.append(payload.sector.strip())
    if payload.client_nameable is not None:
        fields.append("client_nameable = ?")
        values.append(1 if payload.client_nameable else 0)
    if payload.key_metrics is not None:
        fields.append("key_metrics = ?")
        values.append(payload.key_metrics.strip())
    if payload.accreditation_expiry is not None:
        fields.append("accreditation_expiry = ?")
        values.append(payload.accreditation_expiry.strip())

    if fields:
        values.append(id)
        conn.execute(f"UPDATE kb_documents SET {', '.join(fields)} WHERE id = ?;", values)

    if payload.service_ids is not None:
        conn.execute("DELETE FROM kb_document_services WHERE kb_document_id = ?;", (id,))
        for sid in payload.service_ids:
            conn.execute("INSERT INTO kb_document_services (kb_document_id, service_id) VALUES (?, ?);", (id, sid))

    conn.commit()

    # Re-fetch and update vector store (remove if excluded from learning)
    cur = conn.execute("SELECT * FROM kb_documents WHERE id = ?;", (id,))
    updated = dict(cur.fetchone())
    cur_s = conn.execute("SELECT service_id FROM kb_document_services WHERE kb_document_id = ?;", (id,))
    s_ids = [r[0] for r in cur_s.fetchall()]

    vs = get_vector_store()
    if not kb_document_is_prompt_eligible(conn, id):  # excluded, or archived from an NDA-locked bid
        vs.delete_document(id)
    else:
        vs.add_document(
            doc_id=id,
            title=updated["title"],
            content=updated["content"],
            doc_type=updated["type"],
            outcome=updated["outcome"],
            service_ids=s_ids,
        )

    updated["exclude_from_learning"] = bool(updated.get("exclude_from_learning", 0))
    updated["sector"] = updated.get("sector") or ""
    updated["client_nameable"] = bool(1 if updated.get("client_nameable") is None else updated.get("client_nameable"))
    updated["key_metrics"] = updated.get("key_metrics") or ""
    updated["accreditation_expiry"] = updated.get("accreditation_expiry") or ""
    updated["service_ids"] = s_ids
    updated["services"] = s_ids
    return updated


@router.delete("/{id}", status_code=status.HTTP_200_OK)
def delete_kb_document(
    id: int,
    conn: sqlite3.Connection = Depends(get_db),
):
    """Delete a Knowledge Base document from database and vector index."""
    cur = conn.execute("SELECT id FROM kb_documents WHERE id = ?;", (id,))
    if not cur.fetchone():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    conn.execute("DELETE FROM kb_documents WHERE id = ?;", (id,))
    conn.commit()

    # Remove from vector store
    vs = get_vector_store()
    vs.delete_document(id)

    return {"deleted": id, "success": True}
