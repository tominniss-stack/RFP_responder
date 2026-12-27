"""Branded, client-ready PDF export built with ReportLab (A4 or US Letter).

Honours the workspace's Document Template settings: different first page,
header/footer custom text & PNG/JPEG images, company legal registration / VAT /
address footer line, cover subtitle, accent bar, TOC, and Page X of Y numbering.
Strictly omits internal budget_notes, Est. Value, and pricing internal_note fields.
All dynamic text is XML-escaped prior to ReportLab inline formatting.
"""

import io
import re
import sqlite3
from typing import Any, Dict, List
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    Image,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.services.doc_common import (
    build_legal_footer_line,
    decode_raster_data_uri,
    decode_svg_data_uri,
    extract_template_config,
    format_section_heading,
    format_uk_date,
    resolve_template_tokens,
)


def _hex_color(hex_str: str, fallback: str = "#0B6670") -> colors.Color:
    clean = (hex_str or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", clean):
        return colors.HexColor(clean)
    return colors.HexColor(fallback)


def _inline_md_to_rl(text: str) -> str:
    """Safely escape XML entities, then convert **bold**, *italic*, and `code` to ReportLab markup."""
    safe = escape(text or "")
    safe = re.sub(r"`([^`]+)`", r'<font name="Courier" size="9">\1</font>', safe)
    safe = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", safe)
    safe = re.sub(r"\*([^*]+)\*", r"<i>\1</i>", safe)
    return safe


def _fit_image_dims(data_uri: str, max_w_pt: float, max_h_pt: float):
    """Return (kind, obj, width_pt, height_pt) for PNG/JPEG or SVG vector data URIs."""
    buf = decode_raster_data_uri(data_uri)
    if buf:
        try:
            reader = ImageReader(buf)
            iw, ih = reader.getSize()
            if not iw or not ih:
                return None
            scale = min(max_w_pt / iw, max_h_pt / ih)
            return ("raster", reader, iw * scale, ih * scale)
        except Exception:
            return None
    svg_buf = decode_svg_data_uri(data_uri)
    if svg_buf:
        try:
            from svglib.svglib import svg2rlg
            drawing = svg2rlg(svg_buf)
            if not drawing or not drawing.width or not drawing.height:
                return None
            scale = min(max_w_pt / drawing.width, max_h_pt / drawing.height)
            drawing.scale(scale, scale)
            return ("svg", drawing, drawing.width * scale, drawing.height * scale)
        except Exception:
            return None
    return None


def _draw_logo_asset(c: canvas.Canvas, asset, x: float, y: float) -> None:
    kind, obj, iw, ih = asset
    if kind == "raster":
        c.drawImage(obj, x, y, width=iw, height=ih, mask="auto", preserveAspectRatio=True)
    elif kind == "svg":
        from reportlab.graphics import renderPDF
        renderPDF.draw(obj, c, x, y)


def _wrap_text_lines(c: canvas.Canvas, text: str, font: str, size: float, max_w: float, max_lines: int = 2) -> List[str]:
    """Word-wrap text cleanly so statutory company numbers & addresses are never truncated."""
    words = (text or "").split()
    lines: List[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if c.stringWidth(cand, font, size) <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
            if len(lines) == max_lines - 1:
                break
    if cur:
        # Append any remaining words onto the last allowed line if we broke early
        used = sum(len(ln.split()) for ln in lines)
        rest = " ".join(words[used:])
        lines.append(rest if rest else cur)
    return lines[:max_lines]


def _draw_wrapped_center_or_left(c: canvas.Canvas, text: str, x: float, y: float, font: str, size: float, color: colors.Color, max_w: float) -> None:
    """Clip/truncate gracefully for single-line running header labels."""
    c.setFont(font, size)
    c.setFillColor(color)
    out = text
    while out and c.stringWidth(out, font, size) > max_w:
        out = out[:-2]
    if out != text and len(out) > 3:
        out = out[:-1].rstrip() + "…"
    c.drawString(x, y, out)


class _TemplateCanvas(canvas.Canvas):
    """Two-pass canvas rendering configurable header/footer images, text, legal line & Page X of Y."""

    def __init__(
        self,
        *args,
        tpl: Dict[str, Any],
        client_name: str,
        accent: colors.Color,
        pagesize=A4,
        draft_watermark: bool = False,
        **kwargs,
    ):
        super().__init__(*args, pagesize=pagesize, **kwargs)
        self._saved_page_states = []
        self._tpl = tpl
        self._client_name = client_name
        self._accent = accent
        self._pagesize = pagesize
        self._draft_watermark = draft_watermark
        self._header_img = _fit_image_dims(tpl["header_logo"], 32 * mm, 9 * mm) if tpl["header_image_position"] != "none" else None
        self._footer_img = _fit_image_dims(tpl["footer_image"], 38 * mm, 7.5 * mm) if tpl["footer_image_position"] != "none" else None
        self._legal_line = build_legal_footer_line(tpl)

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_chrome(total_pages)
            super().showPage()
        super().save()

    def _draw_footer_block(self, page_num: int, total_pages: int, *, include_page_num: bool, include_footer_text: bool, include_footer_img: bool):
        width, _ = self._pagesize
        margin = 20 * mm
        usable_w = width - 2 * margin
        tpl = self._tpl
        is_centered_badge_with_legal = (
            include_footer_img
            and self._footer_img
            and tpl["footer_image_position"] == "center"
            and bool(self._legal_line)
        )
        y_rule = 29.0 * mm if is_centered_badge_with_legal else (22.0 * mm if (self._legal_line or include_footer_img) else 16.0 * mm)

        self.setStrokeColor(colors.HexColor("#DDDBD4"))
        self.setLineWidth(0.5)
        self.line(margin, y_rule, width - margin, y_rule)

        # Row 1: footer text (left) & Page X of Y (right)
        text_y = y_rule - 4.5 * mm
        page_label = ""
        if include_page_num and tpl["show_page_numbers"]:
            if tpl["different_first_page"]:
                disp_cur = max(1, page_num - 1)
                disp_tot = max(1, total_pages - 1)
            else:
                disp_cur = page_num
                disp_tot = total_pages
            page_label = f"Page {disp_cur} of {disp_tot}"

        if page_label:
            self.setFont("Helvetica", 7.8)
            self.setFillColor(colors.HexColor("#6E7584"))
            self.drawRightString(width - margin, text_y, page_label)

        right_reserve = 28 * mm if page_label else 0
        if include_footer_text and tpl["footer_text"]:
            ftext = resolve_template_tokens(tpl["footer_text"], tpl["agency_name"], self._client_name)
            _draw_wrapped_center_or_left(
                self,
                ftext,
                margin,
                text_y,
                "Helvetica",
                7.8,
                colors.HexColor("#555B69"),
                usable_w - right_reserve,
            )

        # Row 2: legal line (company reg no, VAT, address, contact)
        legal_y = text_y - 4.2 * mm
        img_reserve = 0
        if include_footer_img and self._footer_img:
            _, _, iw, ih = self._footer_img
            pos = tpl["footer_image_position"]
            if pos == "right":
                ix = width - margin - iw
                img_reserve = iw + 4 * mm
            elif pos == "center":
                ix = (width - iw) / 2.0
            else:
                ix = margin
            iy = 4.5 * mm if not self._legal_line else max(3.5 * mm, min(text_y - 2.0 * mm - ih, legal_y - ih * 0.55))
            # If footer image is centered and legal line exists, reserve bottom strip clearly below both legal lines
            if pos == "center" and self._legal_line:
                iy = 3.0 * mm
            _draw_logo_asset(self, self._footer_img, ix, iy)

        if self._legal_line:
            lx = margin
            avail_legal_w = usable_w - img_reserve
            if include_footer_img and self._footer_img and tpl["footer_image_position"] == "left":
                lx = margin + self._footer_img[2] + 4 * mm
                avail_legal_w = usable_w - (self._footer_img[2] + 4 * mm)
            legal_font_size = 6.6
            legal_lines = _wrap_text_lines(
                self,
                self._legal_line,
                "Helvetica",
                legal_font_size,
                max(45 * mm, avail_legal_w),
                max_lines=2,
            )
            self.setFont("Helvetica", legal_font_size)
            self.setFillColor(colors.HexColor("#6E7584"))
            for i, ln in enumerate(legal_lines):
                self.drawString(lx, legal_y - i * 3.0 * mm, ln)

    def _draw_chrome(self, total_pages: int):
        page_num = self._pageNumber
        width, height = self._pagesize
        margin = 20 * mm
        usable_w = width - 2 * margin
        tpl = self._tpl
        is_cover = page_num == 1 and tpl["different_first_page"]

        self.saveState()
        if page_num == 1 and tpl["show_cover_accent_bar"]:
            self.setFillColor(self._accent)
            self.rect(0, height - 9 * mm, width, 9 * mm, stroke=0, fill=1)

        if is_cover:
            if tpl["cover_show_legal_footer"] and (self._legal_line or self._footer_img):
                self._draw_footer_block(
                    page_num,
                    total_pages,
                    include_page_num=False,
                    include_footer_text=False,
                    include_footer_img=True,
                )
            self.restoreState()
            return

        # Running header
        h_line_y = height - 18 * mm
        self.setStrokeColor(colors.HexColor("#DDDBD4"))
        self.setLineWidth(0.5)
        self.line(margin, h_line_y, width - margin, h_line_y)

        header_title = resolve_template_tokens(tpl["header_text"], tpl["agency_name"], self._client_name) if tpl["header_text"] else tpl["agency_name"]
        hdr_text_y = h_line_y + 3.2 * mm
        left_x = margin
        right_x = width - margin

        if self._header_img:
            _, _, iw, ih = self._header_img
            img_y = h_line_y + 2.0 * mm
            if tpl["header_image_position"] == "left":
                _draw_logo_asset(self, self._header_img, margin, img_y)
                left_x = margin + iw + 3.5 * mm
            elif tpl["header_image_position"] == "right":
                _draw_logo_asset(self, self._header_img, width - margin - iw, img_y)
                right_x = width - margin - iw - 3.5 * mm

        if header_title:
            _draw_wrapped_center_or_left(
                self,
                header_title,
                left_x,
                hdr_text_y,
                "Helvetica-Bold",
                8.0,
                colors.HexColor("#555B69"),
                max(30 * mm, (right_x - left_x) * 0.62),
            )
        if tpl["header_show_client"]:
            self.setFont("Helvetica", 8.0)
            self.setFillColor(colors.HexColor("#555B69"))
            self.drawRightString(right_x, hdr_text_y, self._client_name)

        # Optional subtle DRAFT watermark on body pages
        if self._draft_watermark:
            self.saveState()
            self.setFillColor(colors.HexColor("#555B69"))
            if hasattr(self, "setFillAlpha"):
                self.setFillAlpha(0.10)
            self.setFont("Helvetica-Bold", 68)
            self.translate(width / 2.0, height / 2.0)
            self.rotate(42)
            self.drawCentredString(0, 0, "DRAFT")
            self.restoreState()

        # Running footer
        self._draw_footer_block(
            page_num,
            total_pages,
            include_page_num=True,
            include_footer_text=True,
            include_footer_img=True,
        )
        self.restoreState()


def _try_decode_cover_logo(data_uri: str):
    """Return a ReportLab Image/Drawing flowable for PNG, JPEG, or SVG data URIs."""
    buf = decode_raster_data_uri(data_uri)
    if buf:
        try:
            img = Image(buf, width=28 * mm, height=20 * mm, kind="proportional")
            img.hAlign = "LEFT"
            return img
        except Exception:
            return None
    svg_buf = decode_svg_data_uri(data_uri)
    if svg_buf:
        try:
            from svglib.svglib import svg2rlg
            drawing = svg2rlg(svg_buf)
            if drawing and drawing.width and drawing.height:
                scale = min((34 * mm) / drawing.width, (16 * mm) / drawing.height)
                drawing.scale(scale, scale)
                drawing.width *= scale
                drawing.height *= scale
                drawing.hAlign = "LEFT"
                return drawing
        except Exception:
            return None
    return None


def _render_markdown_flowables(md: str, styles: Dict[str, ParagraphStyle], accent: colors.Color, avail_w: float) -> List[Any]:
    flowables: List[Any] = []
    table_buf: List[str] = []

    def flush_table():
        if not table_buf:
            return
        raw_rows = [
            [c.strip() for c in r.strip().strip("|").split("|")]
            for r in table_buf
            if r.strip()
        ]
        table_buf.clear()
        data_rows = []
        for idx, r in enumerate(raw_rows):
            if idx == 1 and all(re.fullmatch(r":?-+:?", cell) for cell in r if cell):
                continue
            data_rows.append(r)
        if not data_rows:
            return

        col_count = max(len(r) for r in data_rows)
        if col_count >= 5:
            col_widths = [avail_w * 0.36] + [(avail_w * 0.64) / (col_count - 1)] * (col_count - 1)
        else:
            col_widths = [avail_w / col_count] * col_count

        table_cells = []
        for r_idx, row in enumerate(data_rows):
            row_cells = []
            for c_idx in range(col_count):
                txt = row[c_idx] if c_idx < len(row) else ""
                p_style = styles["table_header"] if r_idx == 0 else styles["table_cell"]
                row_cells.append(Paragraph(_inline_md_to_rl(txt), p_style))
            table_cells.append(row_cells)

        tbl = Table(table_cells, colWidths=col_widths, repeatRows=1)
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), accent),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F6F5F2")]),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#DDDBD4")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        flowables.append(Spacer(1, 3 * mm))
        flowables.append(tbl)
        flowables.append(Spacer(1, 4 * mm))

    for raw in (md or "").splitlines():
        stripped = raw.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            table_buf.append(stripped)
            continue
        flush_table()

        if not stripped:
            continue
        if re.fullmatch(r"(?:-{3,}|\*{3,}|_{3,})", stripped):
            flowables.append(Spacer(1, 2 * mm))
            flowables.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#DDDBD4"), spaceBefore=2, spaceAfter=6))
            continue
        if stripped.startswith("#### "):
            flowables.append(Paragraph(_inline_md_to_rl(stripped[5:].strip()), styles["h3"]))
        elif stripped.startswith("### "):
            flowables.append(Paragraph(_inline_md_to_rl(stripped[4:].strip()), styles["h3"]))
        elif stripped.startswith("## "):
            flowables.append(Paragraph(_inline_md_to_rl(stripped[3:].strip()), styles["h2"]))
        elif stripped.startswith("# "):
            flowables.append(Paragraph(_inline_md_to_rl(stripped[2:].strip()), styles["h2"]))
        elif stripped.startswith("> "):
            flowables.append(Paragraph(_inline_md_to_rl(stripped[2:].strip()), styles["quote"]))
        elif re.match(r"^[-*]\s+", stripped):
            item_txt = re.sub(r"^[-*]\s+", "", stripped)
            flowables.append(Paragraph(f"•  {_inline_md_to_rl(item_txt)}", styles["bullet"]))
        elif re.match(r"^\d+\.\s+", stripped):
            flowables.append(Paragraph(_inline_md_to_rl(stripped), styles["bullet"]))
        else:
            flowables.append(Paragraph(_inline_md_to_rl(stripped), styles["body"]))

    flush_table()
    return flowables


def build_rfp_pdf_bytes(
    rfp_row: sqlite3.Row,
    sections: List[sqlite3.Row],
    settings_row: Dict[str, Any],
    services_names: List[str],
    *,
    draft_watermark: bool = False,
    strip_markers: bool = False,
) -> bytes:
    """Render a branded, client-ready PDF proposal in memory."""
    tpl = extract_template_config(settings_row)
    agency_name = tpl["agency_name"]
    tagline = tpl["tagline"]
    accent = _hex_color(tpl["accent_color"])
    client_name = str(rfp_row["client_name"] or "Client")
    pagesize = letter if tpl["page_size"] == "letter" else A4
    avail_w = pagesize[0] - 40 * mm

    is_serif = tpl.get("font_preset") == "serif"
    f_reg = "Times-Roman" if is_serif else "Helvetica"
    f_bold = "Times-Bold" if is_serif else "Helvetica-Bold"
    f_ital = "Times-Italic" if is_serif else "Helvetica-Oblique"

    base = getSampleStyleSheet()
    styles: Dict[str, ParagraphStyle] = {
        "kicker": ParagraphStyle("kicker", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=accent, spaceAfter=6),
        "cover_title": ParagraphStyle("cover_title", parent=base["Title"], fontName=f_bold, fontSize=28, leading=33, textColor=colors.HexColor("#15171C"), alignment=0, spaceAfter=10),
        "cover_sub": ParagraphStyle("cover_sub", parent=base["Normal"], fontName=f_reg, fontSize=12, leading=17, textColor=colors.HexColor("#555B69"), spaceAfter=18),
        "meta_label": ParagraphStyle("meta_label", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=colors.HexColor("#555B69")),
        "meta_val": ParagraphStyle("meta_val", parent=base["Normal"], fontName=f_reg, fontSize=10.5, leading=14, textColor=colors.HexColor("#15171C")),
        "sec_num": ParagraphStyle("sec_num", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=accent, spaceBefore=12, spaceAfter=1),
        "sec_title": ParagraphStyle("sec_title", parent=base["Heading1"], fontName=f_bold, fontSize=16, leading=20, textColor=colors.HexColor("#15171C"), spaceAfter=8),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontName=f_bold, fontSize=12.5, leading=16, textColor=colors.HexColor("#15171C"), spaceBefore=10, spaceAfter=4),
        "h3": ParagraphStyle("h3", parent=base["Heading3"], fontName=f_bold, fontSize=10.5, leading=14, textColor=colors.HexColor("#15171C"), spaceBefore=8, spaceAfter=3),
        "body": ParagraphStyle("body", parent=base["Normal"], fontName=f_reg, fontSize=9.8, leading=14.5, textColor=colors.HexColor("#15171C"), spaceAfter=6),
        "bullet": ParagraphStyle("bullet", parent=base["Normal"], fontName=f_reg, fontSize=9.8, leading=14, textColor=colors.HexColor("#15171C"), leftIndent=12, spaceAfter=3),
        "quote": ParagraphStyle("quote", parent=base["Normal"], fontName=f_ital, fontSize=9.5, leading=14, textColor=colors.HexColor("#555B69"), leftIndent=12, spaceBefore=3, spaceAfter=6),
        "muted": ParagraphStyle("muted", parent=base["Normal"], fontName=f_ital, fontSize=9.5, leading=13, textColor=colors.HexColor("#6E7584"), spaceAfter=6),
        "table_header": ParagraphStyle("table_header", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=colors.white),
        "table_cell": ParagraphStyle("table_cell", parent=base["Normal"], fontName=f_reg, fontSize=8.5, leading=11.5, textColor=colors.HexColor("#15171C")),
        "toc_row": ParagraphStyle("toc_row", parent=base["Normal"], fontName=f_reg, fontSize=10, leading=16, textColor=colors.HexColor("#15171C")),
    }

    story: List[Any] = []

    # ---- Cover Page ----
    story.append(Spacer(1, 28 * mm if tpl["different_first_page"] else 14 * mm))
    logo_img = _try_decode_cover_logo(tpl["cover_logo"])
    if logo_img:
        story.append(logo_img)
        story.append(Spacer(1, 8 * mm))

    kicker_text = f"{agency_name.upper()}  ·  {tagline.upper()}" if tpl["cover_show_tagline"] else agency_name.upper()
    story.append(Paragraph(escape(kicker_text), styles["kicker"]))
    story.append(Paragraph(escape(client_name), styles["cover_title"]))
    story.append(Paragraph(escape(tpl["cover_subtitle"]), styles["cover_sub"]))

    rule = Table([[""]], colWidths=[45 * mm], rowHeights=[2.2])
    rule.hAlign = "LEFT"
    rule.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), accent)]))
    story.append(rule)
    story.append(Spacer(1, 18 * mm))

    status_text = (
        f"Submitted {format_uk_date(rfp_row['date_submitted'])}"
        if rfp_row["date_submitted"]
        else str(rfp_row["status"] or "draft").replace("_", " ").capitalize()
    )
    meta_rows = [
        [Paragraph("PREPARED BY", styles["meta_label"]), Paragraph("SERVICES", styles["meta_label"])],
        [Paragraph(escape(agency_name), styles["meta_val"]), Paragraph(escape(", ".join(services_names) if services_names else "General"), styles["meta_val"])],
        [Paragraph("SUBMISSION DEADLINE", styles["meta_label"]), Paragraph("STATUS", styles["meta_label"])],
        [Paragraph(escape(format_uk_date(rfp_row["deadline"])), styles["meta_val"]), Paragraph(escape(status_text), styles["meta_val"])],
    ]
    meta_tbl = Table(meta_rows, colWidths=[avail_w * 0.45, avail_w * 0.55])
    meta_tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LINEBELOW", (0, 1), (-1, 1), 0.5, colors.HexColor("#DDDBD4")),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(meta_tbl)

    if tpl["show_toc"] and sections:
        story.append(Spacer(1, 18 * mm))
        story.append(Paragraph("CONTENTS", styles["meta_label"]))
        story.append(Spacer(1, 3 * mm))
        for idx, sec in enumerate(sections, start=1):
            auto_num, clean_title = format_section_heading(idx, sec["heading"] or f"Section {idx}")
            line_txt = f"{auto_num}.  {escape(clean_title)}" if auto_num else escape(clean_title)
            story.append(Paragraph(line_txt, styles["toc_row"]))

    story.append(PageBreak())

    # ---- Proposal Sections ----
    if not sections:
        story.append(Paragraph("No sections have been added to this proposal yet.", styles["muted"]))
    else:
        for idx, sec in enumerate(sections, start=1):
            auto_num, clean_title = format_section_heading(idx, sec["heading"] or f"Section {idx}")
            if auto_num:
                story.append(Paragraph(f"SECTION {auto_num}", styles["sec_num"]))
            story.append(Paragraph(escape(clean_title), styles["sec_title"]))
            content = (sec["final_content"] or sec["draft_content"] or "").strip()
            if strip_markers and content:
                content = re.sub(r"\s*\[MORE INFO REQUIRED:[^\]]+\]", "", content).strip()
            if not content:
                story.append(Paragraph("[Section pending content]", styles["muted"]))
            else:
                story.extend(_render_markdown_flowables(content, styles, accent, avail_w))
            story.append(Spacer(1, 6 * mm))

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=pagesize,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=24 * mm,
        bottomMargin=27 * mm,
        title=f"{tpl['cover_subtitle']} — {client_name}",
        author=agency_name,
    )

    def _canvas_maker(*args, **kwargs):
        kwargs.setdefault("pagesize", pagesize)
        return _TemplateCanvas(
            *args,
            tpl=tpl,
            client_name=client_name,
            accent=accent,
            draft_watermark=draft_watermark,
            **kwargs,
        )

    doc.build(story, canvasmaker=_canvas_maker)
    return buf.getvalue()
