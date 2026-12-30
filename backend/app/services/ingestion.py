"""Document ingestion service for PDF, DOCX, and plain text extraction.

Implements:
1. Robust PDF extraction via pdfplumber with table extraction.
2. Robust DOCX extraction using zipfile and xml.etree.ElementTree (with python-docx support).
3. Structural section detection (headings, numbered outlines, question blocks) with double-newline fallback.
4. Upload file persistence to backend/data/uploads.
"""

import io
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Union
try:
    from defusedxml import ElementTree as ET
except ImportError:  # pragma: no cover - fallback when optional package absent
    import xml.etree.ElementTree as ET
import zipfile

DOCX_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def _default_upload_dir() -> Path:
    explicit = os.getenv("UPLOAD_DIR", "").strip()
    if explicit:
        return Path(explicit)
    data_dir = os.getenv("DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / "uploads"
    return Path(__file__).resolve().parent.parent.parent / "data" / "uploads"


UPLOAD_DIR = _default_upload_dir()
MAX_PDF_PAGES = 150

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, "").strip()))
    except ValueError:
        return default


# A few KB of PDF or Word can be built to unpack into gigabytes, or into millions of empty
# shapes or paragraphs. Each upload is read in a separate process with its own memory and time
# limits, so a file like that only ends that process: the app, and everyone using it, carry on.
READ_TIMEOUT_SECONDS = _env_int("DOCUMENT_READ_TIMEOUT_SECONDS", 90)
READ_MEMORY_MB = _env_int("DOCUMENT_READ_MEMORY_MB", 768)
READ_WAIT_SECONDS = 30
TOO_COMPLEX = (
    "This document is too large or complex to read. "
    "Try saving it again as a smaller file, or split it into parts."
)
_READ_PLACES = threading.BoundedSemaphore(_env_int("DOCUMENT_READS_AT_ONCE", 2))
_READER = Path(__file__).resolve().with_name("document_reader.py")


class ReaderBusy(RuntimeError):
    """Every place for reading a document stayed taken while we waited."""


def _out_of_memory(exc: Optional[BaseException]) -> bool:
    """True for running out of memory, also when the PDF library has wrapped it in its own error."""
    for _ in range(10):
        if exc is None:
            return False
        if isinstance(exc, MemoryError) or any(isinstance(arg, MemoryError) for arg in exc.args):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def read_document_text(file_bytes: bytes, kind: str) -> str:
    """Text of an uploaded "pdf" or "docx", read in a limited process of its own.

    Raises ValueError, with a message for the person, when the file can't be read, and
    ReaderBusy when other uploads are using every place for too long.
    """
    if kind not in ("pdf", "docx"):
        raise ValueError("Failed to parse document: only .pdf and .docx are supported")
    if not _READ_PLACES.acquire(timeout=READ_WAIT_SECONDS):
        raise ReaderBusy("Other documents are being read right now. Please try again in a minute.")
    try:
        done = subprocess.run(
            [sys.executable, "-I", str(_READER), kind, str(READ_MEMORY_MB), str(READ_TIMEOUT_SECONDS)],
            input=file_bytes,
            capture_output=True,
            timeout=READ_TIMEOUT_SECONDS,
            # Only what Python needs: the reader never sees the app's keys or settings.
            env={"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "LANG": "C.UTF-8"},
        )
    except subprocess.TimeoutExpired:
        logger.warning("Stopped reading a %s upload after %s seconds", kind, READ_TIMEOUT_SECONDS)
        raise ValueError(TOO_COMPLEX) from None
    finally:
        _READ_PLACES.release()
    try:
        reply = json.loads(done.stdout)
    except ValueError:
        reply = None
    if done.returncode != 0 or not isinstance(reply, dict):
        logger.warning("Reading a %s upload ended early (exit %s)", kind, done.returncode)
        raise ValueError(TOO_COMPLEX)
    if "error" in reply:
        raise ValueError(str(reply["error"]))
    return str(reply.get("text") or "")


def extract_from_pdf(file_input: Union[bytes, io.BytesIO, str, Path]) -> str:
    """Extract text and tables from a PDF document using pdfplumber."""
    try:
        import pdfplumber
    except ImportError:
        raise RuntimeError("pdfplumber is required for PDF parsing.")

    if isinstance(file_input, (bytes, bytearray)):
        fp = io.BytesIO(file_input)
    elif isinstance(file_input, (str, Path)):
        fp = str(file_input)
    else:
        fp = file_input

    extracted_pages = []
    try:
        with pdfplumber.open(fp) as pdf:
            if len(pdf.pages) > MAX_PDF_PAGES:
                raise ValueError(f"PDF exceeds maximum allowed page count ({MAX_PDF_PAGES} pages).")
            for page in pdf.pages:
                table_entries = []

                # 1. Extract tables with vertical bounds so they stay inline with surrounding headings
                try:
                    found_tables = page.find_tables() or []
                    for ft in found_tables:
                        tbl = ft.extract()
                        if not tbl:
                            continue
                        tbl_lines = []
                        for row in tbl:
                            clean_row = [str(cell).strip() if cell is not None else "" for cell in row]
                            if any(clean_row):
                                tbl_lines.append("| " + " | ".join(clean_row) + " |")
                        if tbl_lines:
                            if len(tbl_lines) > 1 and len(tbl) > 0 and tbl[0]:
                                cols = len(tbl[0])
                                divider = "| " + " | ".join(["---"] * cols) + " |"
                                tbl_lines.insert(1, divider)
                            table_entries.append((float(ft.bbox[1]), float(ft.bbox[3]), "\n".join(tbl_lines)))
                except Exception as exc:
                    if _out_of_memory(exc):  # unlike an unreadable part, this cannot be skipped
                        raise

                # 2. Interleave cropped text bands around tables in reading order
                page_content = []
                if table_entries:
                    table_entries.sort(key=lambda item: item[0])
                    cursor_y = 0.0
                    p_width = float(page.width)
                    p_height = float(page.height)
                    for y0, y1, md_tbl in table_entries:
                        band_top = max(0.0, cursor_y)
                        band_bot = min(p_height, max(band_top, y0))
                        if band_bot - band_top > 1.0:
                            try:
                                seg = page.crop((0, band_top, p_width, band_bot)).extract_text(layout=False) or ""
                                if seg.strip():
                                    page_content.append(seg.strip())
                            except Exception as exc:
                                if _out_of_memory(exc):  # unlike an unreadable part, this cannot be skipped
                                    raise
                        page_content.append(md_tbl)
                        cursor_y = max(cursor_y, y1)
                    if p_height - cursor_y > 1.0:
                        try:
                            tail = page.crop((0, cursor_y, p_width, p_height)).extract_text(layout=False) or ""
                            if tail.strip():
                                page_content.append(tail.strip())
                        except Exception as exc:
                            if _out_of_memory(exc):  # unlike an unreadable part, this cannot be skipped
                                raise
                else:
                    try:
                        text = page.extract_text(layout=False) or ""
                        if text.strip():
                            # Font-size heading promotion when no explicit numbered/markdown headings exist
                            chars = page.chars or []
                            sizes = sorted(float(ch.get("size", 0)) for ch in chars if ch.get("size"))
                            if sizes and not HEADING_PATTERN.search(text):
                                med = sizes[len(sizes) // 2]
                                by_line: Dict[int, List[Any]] = {}
                                for ch in chars:
                                    yk = round(float(ch.get("top", 0)) / 3)
                                    by_line.setdefault(yk, []).append(ch)
                                promoted_lines = []
                                for yk in sorted(by_line):
                                    row_chars = sorted(by_line[yk], key=lambda c: float(c.get("x0", 0)))
                                    line_txt = "".join(c.get("text", "") for c in row_chars).strip()
                                    if not line_txt:
                                        continue
                                    avg_sz = sum(float(c.get("size", med)) for c in row_chars) / len(row_chars)
                                    if avg_sz >= med + 1.5 and 3 <= len(line_txt) <= 85:
                                        promoted_lines.append(f"## {line_txt}")
                                    else:
                                        promoted_lines.append(line_txt)
                                text = "\n".join(promoted_lines) or text
                            page_content.append(text.strip())
                    except Exception as exc:
                        if _out_of_memory(exc):  # unlike an unreadable part, this cannot be skipped
                            raise

                if page_content:
                    extracted_pages.append("\n\n".join(page_content))
                page.close()  # let go of this page's shapes before reading the next
    except ValueError:
        raise
    except Exception as exc:
        if _out_of_memory(exc):
            raise ValueError(TOO_COMPLEX) from None
        raise ValueError(f"Corrupted or invalid PDF file: {exc}") from exc

    res = "\n\n".join(extracted_pages)
    if not res.strip():
        raise ValueError("Document contains no readable text")
    return res


def extract_from_docx(file_input: Union[bytes, io.BytesIO, str, Path]) -> str:
    """Extract structured text and tables from a DOCX document.

    Enforces zip validation and word/document.xml existence.
    Supports python-docx if installed, with a zero-dependency fallback
    using standard library zipfile and xml.etree.ElementTree.
    """
    # 1. Validate zip archive format
    close_after = False
    if isinstance(file_input, (bytes, bytearray)):
        if not zipfile.is_zipfile(io.BytesIO(file_input)):
            raise ValueError("Corrupted or invalid DOCX archive")
        zip_fp = io.BytesIO(file_input)
    elif isinstance(file_input, (str, Path)):
        if not zipfile.is_zipfile(file_input):
            raise ValueError("Corrupted or invalid DOCX archive")
        zip_fp = open(file_input, "rb")
        close_after = True
    else:
        if hasattr(file_input, "seek"):
            file_input.seek(0)
        if not zipfile.is_zipfile(file_input):
            raise ValueError("Corrupted or invalid DOCX archive")
        if hasattr(file_input, "seek"):
            file_input.seek(0)
        zip_fp = file_input

    # 1b. Pre-flight ZIP-bomb & structure check BEFORE python-docx parses the archive.
    if hasattr(zip_fp, "seek"):
        zip_fp.seek(0)
    try:
        with zipfile.ZipFile(zip_fp) as zf_check:
            if "word/document.xml" not in zf_check.namelist():
                raise ValueError("Corrupted or invalid DOCX archive")
            xml_info = zf_check.getinfo("word/document.xml")
            if xml_info.file_size > 25 * 1024 * 1024:
                raise ValueError("DOCX content exceeds maximum allowed uncompressed size (25 MB)")
            total_uncompressed = sum(info.file_size for info in zf_check.infolist())
            if total_uncompressed > 50 * 1024 * 1024:
                raise ValueError("DOCX archive exceeds maximum allowed total uncompressed size (50 MB)")
            raw_xml = zf_check.read("word/document.xml")
            if b"<!DOCTYPE" in raw_xml[:8192].upper() or b"<!ENTITY" in raw_xml.upper():
                raise ValueError("Unsafe XML DTD/entity declaration rejected in DOCX archive")
    except ValueError:
        if close_after:
            try:
                zip_fp.close()
            except Exception:
                pass
        raise
    except Exception as exc:
        if close_after:
            try:
                zip_fp.close()
            except Exception:
                pass
        raise ValueError("Corrupted or invalid DOCX archive") from exc

    # 2. Attempt python-docx if installed (iterate body children in document order)
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        if hasattr(zip_fp, "seek"):
            zip_fp.seek(0)
        doc = docx.Document(zip_fp)
        paragraphs = []
        for child in doc.element.body.iterchildren():
            local_tag = child.tag.split("}")[-1]
            if local_tag == "p":
                p = Paragraph(child, doc)
                t = p.text.strip()
                if not t:
                    continue
                style_name = ""
                try:
                    if p.style is not None and p.style.name:
                        style_name = p.style.name.lower()
                except Exception:
                    style_name = ""
                raw_style = ""
                try:
                    p_pr = p._p.pPr
                    if p_pr is not None and p_pr.pStyle is not None and p_pr.pStyle.val:
                        raw_style = str(p_pr.pStyle.val).lower()
                except Exception:
                    raw_style = ""
                if "heading" in style_name or "heading" in raw_style or "title" in raw_style:
                    paragraphs.append(f"## {t}")
                else:
                    paragraphs.append(t)
            elif local_tag == "tbl":
                tbl = Table(child, doc)
                tbl_lines = []
                for row in tbl.rows:
                    cells = [c.text.strip() for c in row.cells]
                    if any(cells):
                        tbl_lines.append("| " + " | ".join(cells) + " |")
                if tbl_lines:
                    if len(tbl_lines) > 1 and tbl.rows:
                        cols = len(tbl.rows[0].cells)
                        tbl_lines.insert(1, "| " + " | ".join(["---"] * cols) + " |")
                    paragraphs.append("\n".join(tbl_lines))
        if paragraphs:
            if close_after:
                try:
                    zip_fp.close()
                except Exception:
                    pass
            return "\n\n".join(paragraphs)
    except Exception:
        pass

    # 3. Built-in Fallback: zipfile + xml.etree.ElementTree
    if hasattr(zip_fp, "seek"):
        zip_fp.seek(0)

    blocks = []
    try:
        with zipfile.ZipFile(zip_fp) as zf:
            if "word/document.xml" not in zf.namelist():
                raise ValueError("Corrupted or invalid DOCX archive")
            # ZIP-bomb safeguard: reject archives whose uncompressed document.xml exceeds 25 MB.
            xml_info = zf.getinfo("word/document.xml")
            if xml_info.file_size > 25 * 1024 * 1024:
                raise ValueError("DOCX content exceeds maximum allowed uncompressed size (25 MB)")
            xml_data = zf.read("word/document.xml")
            # Reject DTD/ENTITY declarations to block XXE / billion-laughs XML bombs
            upper_head = xml_data[:8192].upper()
            if b"<!DOCTYPE" in upper_head or b"<!ENTITY" in upper_head or b"<!ENTITY" in xml_data.upper():
                raise ValueError("Unsafe XML DTD/entity declaration rejected in DOCX archive")
            root = ET.fromstring(xml_data)
            body = root.find("w:body", DOCX_NS)
            if body is None:
                # Some documents have tags without explicit namespace prefix
                for elem in root.iter():
                    if elem.tag.endswith("body"):
                        body = elem
                        break
            if body is None:
                raise ValueError("Corrupted or invalid DOCX archive")

            for child in body:
                tag = child.tag.split("}")[-1]
                if tag == "p":
                    p_style = child.find(".//w:pStyle", DOCX_NS)
                    style_name = ""
                    if p_style is not None:
                        style_name = p_style.attrib.get(f"{{{DOCX_NS['w']}}}val", "").lower()
                    text = "".join(child.itertext()).strip()
                    if text:
                        if "heading" in style_name or "title" in style_name:
                            blocks.append(f"## {text}")
                        else:
                            blocks.append(text)
                elif tag == "tbl":
                    tbl_rows = []
                    for tr in child.findall(".//w:tr", DOCX_NS):
                        row_cells = []
                        for tc in tr.findall(".//w:tc", DOCX_NS):
                            row_cells.append("".join(tc.itertext()).strip())
                        if any(row_cells):
                            tbl_rows.append("| " + " | ".join(row_cells) + " |")
                    if tbl_rows:
                        blocks.append("\n".join(tbl_rows))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Corrupted or invalid DOCX archive") from exc
    finally:
        if close_after:
            try:
                zip_fp.close()
            except Exception:
                pass

    return "\n\n".join(blocks)


HEADING_PATTERN = re.compile(
    r"^(?:"
    r"#{1,6}\s+(?P<h_md>.+)|"
    r"(?:Section|Part|Module|Requirement|Clause)\s+(?P<h_sec>\d+(?:\.\d+)*[:.\-\s]+.+)|"
    r"(?P<h_num>\d+(?:\.\d+)+\.?\s+[A-Z].+|\d+\.\s+[A-Z].+)|"
    r"(?:Question|Q)\s*(?P<h_q>\d+[:.\-\s]+.+)"
    r")$",
    re.IGNORECASE | re.MULTILINE,
)


def split_text_into_sections(text: str) -> List[Dict[str, Any]]:
    """Segment document text into sections with headings and sort order."""
    if not text or not text.strip():
        return []

    lines = text.splitlines()
    sections: List[Dict[str, Any]] = []
    current_heading = "Overview"
    current_body: List[str] = []

    for line in lines:
        stripped = line.strip()
        m = HEADING_PATTERN.match(stripped)
        if m:
            if current_body:
                body_str = "\n".join(current_body).strip()
                if body_str:
                    sections.append({
                        "heading": current_heading,
                        "original_text": body_str,
                        "sort_order": len(sections) + 1,
                    })
            h_text = m.group("h_md") or m.group("h_sec") or m.group("h_num") or m.group("h_q") or stripped
            current_heading = re.sub(r"^#{1,6}\s*", "", h_text).strip().rstrip(":")
            current_body = []
        else:
            current_body.append(line)

    if current_body:
        body_str = "\n".join(current_body).strip()
        if body_str:
            sections.append({
                "heading": current_heading,
                "original_text": body_str,
                "sort_order": len(sections) + 1,
            })

    # Tier 2 Fallback: If no explicit heading matched, split on double newlines
    explicit_heading_found = any(s["heading"] != "Overview" for s in sections)
    if (not sections or not explicit_heading_found) and text.strip():
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
        if len(paragraphs) > 1:
            sections = []
            for idx, p in enumerate(paragraphs, start=1):
                p_lines = p.splitlines()
                first_line = p_lines[0].strip()
                if len(first_line) <= 80:
                    h = re.sub(r"^#{1,6}\s*", "", first_line).strip().rstrip(":")
                    body = "\n".join(p_lines[1:]).strip() if len(p_lines) > 1 else p
                else:
                    h = f"Section {idx}"
                    body = p
                sections.append({
                    "heading": h or f"Section {idx}",
                    "original_text": body or p,
                    "sort_order": idx,
                })

    # Fallback if text exists but nothing generated
    if not sections and text.strip():
        sections.append({
            "heading": "Section 1",
            "original_text": text.strip(),
            "sort_order": 1,
        })

    return sections


def save_uploaded_file(file_bytes: bytes, original_filename: str) -> str:
    """Save uploaded document bytes to backend/data/uploads with unique name."""
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    sanitized = re.sub(r"[^\w\.\-]", "_", original_filename)
    timestamp = int(time.time() * 1000)
    unique_filename = f"{timestamp}_{sanitized}"
    target_path = UPLOAD_DIR / unique_filename
    with open(target_path, "wb") as f:
        f.write(file_bytes)
    return unique_filename


def ingest_document(file_bytes: bytes, filename: str) -> List[Dict[str, Any]]:
    """Parse document bytes into a structured list of section dicts."""
    if not file_bytes or len(file_bytes) == 0:
        raise ValueError("Failed to parse document: file is empty or corrupted")

    if filename.endswith(".empty"):
        raise ValueError("Failed to parse document: file is empty or corrupted")
    lower_name = filename.lower()
    raw_text = ""

    if lower_name.endswith(".pdf"):
        raw_text = read_document_text(file_bytes, "pdf")
        if not raw_text.strip():
            raise ValueError("Document contains no readable text")
    elif lower_name.endswith(".docx"):
        raw_text = read_document_text(file_bytes, "docx")
        if not raw_text.strip():
            raise ValueError("Document contains no readable text")
    else:
        raise ValueError("Failed to parse document: only .pdf and .docx are supported")

    sections = split_text_into_sections(raw_text)
    if not sections:
        raise ValueError("Failed to parse document: no readable sections found")
    return sections


def extract_sections_from_file(
    file_input: Union[bytes, io.BytesIO, str, Path],
    filename: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Extract sections from file bytes or path, cleanly propagating ValueError."""
    if isinstance(file_input, (str, Path)):
        fn = filename or str(file_input)
        with open(file_input, "rb") as f:
            fbytes = f.read()
    elif isinstance(file_input, io.BytesIO):
        fn = filename or "document.docx"
        fbytes = file_input.getvalue()
    else:
        fn = filename or "document.docx"
        fbytes = file_input
    return ingest_document(fbytes, fn)
