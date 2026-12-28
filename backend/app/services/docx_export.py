"""Client-ready Word (.docx) export built with python-docx.

Honours the workspace's Document Template settings: different first page,
header/footer custom text & PNG/JPEG images, company legal registration / VAT /
address footer line, cover subtitle, TOC, page size (A4 / Letter), and dynamic
Word PAGE / NUMPAGES fields. Strictly omits internal budget_notes, Est. Value,
and pricing internal_note fields.
"""

import io
import re
import sqlite3
from typing import Any, Dict, List

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Inches, Mm, Pt, RGBColor

from app.services.doc_common import (
    build_legal_footer_line,
    decode_raster_data_uri,
    extract_template_config,
    format_section_heading,
    format_uk_date,
    resolve_template_tokens,
)


# Characters a Word file can't hold. They arrive in pasted or generated text.
_NOT_ALLOWED_IN_WORD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _clean(value: Any) -> Any:
    return _NOT_ALLOWED_IN_WORD.sub("", value) if isinstance(value, str) else value


def _clean_row(row: Any) -> Dict[str, Any]:
    return {key: _clean(row[key]) for key in row.keys()}


def _hex_to_rgb(hex_str: str, fallback=(11, 102, 112)) -> tuple:
    clean = (hex_str or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", clean):
        return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
    return fallback


def _append_xml_field(paragraph, field_name: str, font_size: float = 8.0, color_rgb=(110, 117, 132)) -> None:
    """Insert a live Word field (e.g. PAGE or NUMPAGES)."""
    run = paragraph.add_run()
    run.font.size = Pt(font_size)
    run.font.color.rgb = RGBColor(*color_rgb)
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {field_name} "
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_sep)
    run._r.append(fld_end)


def _add_inline_runs(paragraph, text: str) -> None:
    """Render **bold**, *italic*, and `code` inline runs cleanly."""
    pattern = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)")
    pos = 0
    for match in pattern.finditer(text):
        if match.start() > pos:
            paragraph.add_run(text[pos:match.start()])
        token = match.group(0)
        if token.startswith("**") and token.endswith("**"):
            run = paragraph.add_run(token[2:-2])
            run.bold = True
        elif token.startswith("*") and token.endswith("*"):
            run = paragraph.add_run(token[1:-1])
            run.italic = True
        elif token.startswith("`") and token.endswith("`"):
            run = paragraph.add_run(token[1:-1])
            run.font.name = "Courier New"
            run.font.size = Pt(9.5)
        pos = match.end()
    if pos < len(text):
        paragraph.add_run(text[pos:])


_RULE = re.compile(r"-{3,}|\*{3,}|_{3,}")


def _add_rule(doc: Document) -> None:
    """Draw a Markdown '---' as a thin line across the page."""
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for name, value in (("val", "single"), ("sz", "4"), ("space", "1"), ("color", "DDDBD4")):
        bottom.set(qn(f"w:{name}"), value)
    borders.append(bottom)
    doc.add_paragraph()._p.get_or_add_pPr().append(borders)


def _append_markdown_to_doc(doc: Document, md: str) -> None:
    lines = (md or "").splitlines()
    table_buf: List[str] = []

    def flush_table():
        if not table_buf:
            return
        rows = [
            [c.strip() for c in r.strip().strip("|").split("|")]
            for r in table_buf
            if r.strip()
        ]
        table_buf.clear()
        if not rows:
            return
        data_rows = []
        for idx, r in enumerate(rows):
            if idx == 1 and all(re.fullmatch(r":?-+:?", cell) for cell in r if cell):
                continue
            data_rows.append(r)
        if not data_rows:
            return
        col_count = max(len(r) for r in data_rows)
        tbl = doc.add_table(rows=len(data_rows), cols=col_count)
        tbl.style = "Light List Accent 1" if "Light List Accent 1" in [s.name for s in doc.styles] else "Table Grid"
        for r_idx, row in enumerate(data_rows):
            for c_idx in range(col_count):
                cell_text = row[c_idx] if c_idx < len(row) else ""
                p = tbl.cell(r_idx, c_idx).paragraphs[0]
                p.text = ""
                _add_inline_runs(p, cell_text)
                if r_idx == 0:
                    for run in p.runs:
                        run.bold = True
        doc.add_paragraph("")

    for raw in lines:
        stripped = raw.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            table_buf.append(stripped)
            continue
        flush_table()

        if not stripped:
            continue
        if _RULE.fullmatch(stripped):
            _add_rule(doc)
            continue
        if stripped.startswith("#### "):
            doc.add_heading(stripped[5:].strip(), level=4)
        elif stripped.startswith("### "):
            doc.add_heading(stripped[4:].strip(), level=3)
        elif stripped.startswith("## "):
            doc.add_heading(stripped[3:].strip(), level=2)
        elif stripped.startswith("# "):
            doc.add_heading(stripped[2:].strip(), level=1)
        elif stripped.startswith("> "):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.35)
            run = p.add_run(stripped[2:].strip())
            run.italic = True
        elif re.match(r"^[-*]\s+", stripped):
            p = doc.add_paragraph(style="List Bullet")
            _add_inline_runs(p, re.sub(r"^[-*]\s+", "", stripped))
        elif re.match(r"^\d+\.\s+", stripped):
            p = doc.add_paragraph(style="List Number")
            _add_inline_runs(p, re.sub(r"^\d+\.\s+", "", stripped))
        else:
            p = doc.add_paragraph()
            _add_inline_runs(p, stripped)

    flush_table()


def _remove_table_borders(table) -> None:
    tbl_pr = table._tbl.tblPr
    borders = parse_xml(
        '<w:tblBorders xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/>'
        '<w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/>'
        '</w:tblBorders>'
    )
    tbl_pr.append(borders)


def _populate_header(header_obj, tpl: Dict[str, Any], client_name: str, avail_width_mm: float) -> None:
    header_obj.is_linked_to_previous = False
    p0 = header_obj.paragraphs[0]
    p0.text = ""
    hdr_text = resolve_template_tokens(tpl["header_text"], tpl["agency_name"], client_name) if tpl["header_text"] else tpl["agency_name"]
    img_buf = decode_raster_data_uri(tpl["header_logo"]) if tpl["header_image_position"] != "none" else None

    tbl = header_obj.add_table(rows=1, cols=2, width=Mm(avail_width_mm))
    _remove_table_borders(tbl)
    left_p = tbl.cell(0, 0).paragraphs[0]
    right_p = tbl.cell(0, 1).paragraphs[0]
    right_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    if img_buf and tpl["header_image_position"] == "left":
        left_p.add_run().add_picture(img_buf, height=Mm(8))
        if hdr_text:
            r = left_p.add_run(f"   {hdr_text}")
            r.font.size = Pt(8.5)
            r.font.bold = True
            r.font.color.rgb = RGBColor(85, 91, 105)
        if tpl["header_show_client"]:
            rc = right_p.add_run(client_name)
            rc.font.size = Pt(8.5)
            rc.font.color.rgb = RGBColor(85, 91, 105)
    elif img_buf and tpl["header_image_position"] == "right":
        if hdr_text:
            r = left_p.add_run(hdr_text)
            r.font.size = Pt(8.5)
            r.font.bold = True
            r.font.color.rgb = RGBColor(85, 91, 105)
        if tpl["header_show_client"]:
            rc = right_p.add_run(f"{client_name}   ")
            rc.font.size = Pt(8.5)
            rc.font.color.rgb = RGBColor(85, 91, 105)
        right_p.add_run().add_picture(img_buf, height=Mm(8))
    else:
        if hdr_text:
            r = left_p.add_run(hdr_text)
            r.font.size = Pt(8.5)
            r.font.bold = True
            r.font.color.rgb = RGBColor(85, 91, 105)
        if tpl["header_show_client"]:
            rc = right_p.add_run(client_name)
            rc.font.size = Pt(8.5)
            rc.font.color.rgb = RGBColor(85, 91, 105)


def _populate_footer(footer_obj, tpl: Dict[str, Any], client_name: str, *, include_text: bool, include_page_num: bool) -> None:
    footer_obj.is_linked_to_previous = False
    p = footer_obj.paragraphs[0]
    p.text = ""
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    legal_line = build_legal_footer_line(tpl)

    if include_text and tpl["footer_text"]:
        ftext = resolve_template_tokens(tpl["footer_text"], tpl["agency_name"], client_name)
        fr = p.add_run(ftext)
        fr.font.size = Pt(8)
        fr.font.color.rgb = RGBColor(85, 91, 105)
        if include_page_num and tpl["show_page_numbers"]:
            sep = p.add_run("   ·   Page ")
            sep.font.size = Pt(8)
            sep.font.color.rgb = RGBColor(110, 117, 132)
            _append_xml_field(p, "PAGE", 8.0)
            of_r = p.add_run(" of ")
            of_r.font.size = Pt(8)
            of_r.font.color.rgb = RGBColor(110, 117, 132)
            _append_xml_field(p, "NUMPAGES", 8.0)
    elif include_page_num and tpl["show_page_numbers"]:
        sep = p.add_run("Page ")
        sep.font.size = Pt(8)
        sep.font.color.rgb = RGBColor(110, 117, 132)
        _append_xml_field(p, "PAGE", 8.0)
        of_r = p.add_run(" of ")
        of_r.font.size = Pt(8)
        of_r.font.color.rgb = RGBColor(110, 117, 132)
        _append_xml_field(p, "NUMPAGES", 8.0)

    if legal_line:
        lp = footer_obj.add_paragraph()
        lp.alignment = WD_ALIGN_PARAGRAPH.LEFT
        lr = lp.add_run(legal_line)
        lr.font.size = Pt(7)
        lr.font.color.rgb = RGBColor(110, 117, 132)

    img_buf = decode_raster_data_uri(tpl["footer_image"]) if tpl["footer_image_position"] != "none" else None
    if img_buf:
        ip = footer_obj.add_paragraph()
        pos_map = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
        }
        ip.alignment = pos_map.get(tpl["footer_image_position"], WD_ALIGN_PARAGRAPH.LEFT)
        ip.add_run().add_picture(img_buf, height=Mm(9))


def build_rfp_docx_bytes(
    rfp_row: sqlite3.Row,
    sections: List[sqlite3.Row],
    settings_row: Dict[str, Any],
    services_names: List[str],
) -> bytes:
    """Render a branded, client-ready .docx proposal in memory."""
    rfp_row, settings_row = _clean_row(rfp_row), _clean_row(settings_row)
    sections = [_clean_row(s) for s in sections]
    services_names = [_clean(name) for name in services_names]
    doc = Document()
    tpl = extract_template_config(settings_row)
    agency_name = tpl["agency_name"]
    tagline = tpl["tagline"]
    client_name = str(rfp_row["client_name"] or "Client")
    accent_rgb = _hex_to_rgb(tpl["accent_color"])

    # Page geometry & different-first-page setting
    sec0 = doc.sections[0]
    if tpl["page_size"] == "letter":
        sec0.page_width = Inches(8.5)
        sec0.page_height = Inches(11.0)
        avail_width_mm = 175.0
    else:
        sec0.page_width = Mm(210)
        sec0.page_height = Mm(297)
        avail_width_mm = 170.0
    sec0.left_margin = Mm(20)
    sec0.right_margin = Mm(20)
    sec0.top_margin = Mm(22)
    sec0.bottom_margin = Mm(22)
    sec0.different_first_page_header_footer = bool(tpl["different_first_page"])

    _populate_header(sec0.header, tpl, client_name, avail_width_mm)
    _populate_footer(sec0.footer, tpl, client_name, include_text=True, include_page_num=True)

    if tpl["different_first_page"]:
        sec0.first_page_header.is_linked_to_previous = False
        sec0.first_page_header.paragraphs[0].text = ""
        if tpl["cover_show_legal_footer"]:
            _populate_footer(sec0.first_page_footer, tpl, client_name, include_text=False, include_page_num=False)
        else:
            sec0.first_page_footer.is_linked_to_previous = False
            sec0.first_page_footer.paragraphs[0].text = ""

    # Base typography matching workspace font_preset
    normal_style = doc.styles["Normal"]
    fp = tpl.get("font_preset") or "sans"
    normal_style.font.name = "Georgia" if fp == "serif" else ("IBM Plex Sans" if fp == "plex" else "Calibri")
    normal_style.font.size = Pt(10.5)

    # Cover block
    cover_logo_buf = decode_raster_data_uri(tpl["cover_logo"])
    if cover_logo_buf:
        lp = doc.add_paragraph()
        lp.add_run().add_picture(cover_logo_buf, height=Mm(14))

    kicker = doc.add_paragraph()
    kicker_txt = f"{agency_name.upper()}  ·  {tagline.upper()}" if tpl["cover_show_tagline"] else agency_name.upper()
    kr = kicker.add_run(kicker_txt)
    kr.font.size = Pt(9)
    kr.font.bold = True
    kr.font.color.rgb = RGBColor(*accent_rgb)

    title_p = doc.add_paragraph()
    tr = title_p.add_run(client_name)
    tr.font.size = Pt(26)
    tr.font.bold = True
    tr.font.color.rgb = RGBColor(21, 23, 28)

    sub_p = doc.add_paragraph()
    sr = sub_p.add_run(tpl["cover_subtitle"])
    sr.font.size = Pt(12)
    sr.font.color.rgb = RGBColor(85, 91, 105)

    meta_parts = []
    if services_names:
        meta_parts.append(f"Services: {', '.join(services_names)}")
    if rfp_row["deadline"]:
        meta_parts.append(f"Submission deadline: {format_uk_date(rfp_row['deadline'])}")
    if rfp_row["date_submitted"]:
        meta_parts.append(f"Submitted: {format_uk_date(rfp_row['date_submitted'])}")
    elif rfp_row["status"]:
        meta_parts.append(f"Status: {str(rfp_row['status']).replace('_', ' ').capitalize()}")
    if meta_parts:
        mp = doc.add_paragraph("  |  ".join(meta_parts))
        mp.runs[0].font.size = Pt(9.5)
        mp.runs[0].font.color.rgb = RGBColor(85, 91, 105)

    if tpl["show_cover_accent_bar"]:
        divider = doc.add_paragraph()
        divider.paragraph_format.space_after = Pt(16)
        divider_run = divider.add_run("_" * 72)
        divider_run.font.color.rgb = RGBColor(*accent_rgb)

    if tpl["show_toc"] and sections:
        toc_h = doc.add_paragraph()
        thr = toc_h.add_run("CONTENTS")
        thr.font.size = Pt(8.5)
        thr.font.bold = True
        thr.font.color.rgb = RGBColor(85, 91, 105)
        for idx, sec in enumerate(sections, start=1):
            auto_num, clean_title = format_section_heading(idx, sec["heading"] or f"Section {idx}")
            line = f"{auto_num}.  {clean_title}" if auto_num else clean_title
            tp = doc.add_paragraph(line)
            tp.paragraph_format.space_after = Pt(2)
            for run in tp.runs:
                run.font.size = Pt(10)

    if tpl["different_first_page"]:
        doc.add_page_break()

    # Sections
    for idx, sec in enumerate(sections, start=1):
        auto_num, clean_title = format_section_heading(idx, sec["heading"] or f"Section {idx}")
        heading_line = f"{auto_num}. {clean_title}" if auto_num else clean_title
        h = doc.add_heading(heading_line, level=1)
        for run in h.runs:
            run.font.color.rgb = RGBColor(*accent_rgb)

        content = (sec["final_content"] or sec["draft_content"] or "").strip()
        if not content:
            p = doc.add_paragraph()
            r = p.add_run("[Section pending content]")
            r.italic = True
            r.font.color.rgb = RGBColor(120, 120, 120)
        else:
            _append_markdown_to_doc(doc, content)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
