"""Logos that unpack into hundreds of megabytes can't take the app down.

Before, a 410 KB logo of 12,000 x 12,000 pixels, set by a brand lead, crashed a 1 GB server
the first time anyone exported a PDF. So did an SVG logo with such an image inside it.
"""

import base64
import io
import sqlite3
import struct
import zlib

from PIL import Image

from app.services.doc_common import LOGO_PIXELS_IN_PDF, pdf_logo
from tests.test_review_and_input_safety import _AppTest


def png(width, height):
    """A plain PNG data URI: small as a file, width x height x 3 bytes once unpacked."""
    squeeze = zlib.compressobj(9)
    row = b"\x00" + b"\x7f" * (width * 3)
    pixels = b"".join(squeeze.compress(row) for _ in range(height)) + squeeze.flush()

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", pixels)
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(data).decode()


def svg_holding(image_uri):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="200" height="80">'
        f'<image width="200" height="80" xlink:href="{image_uri}"/></svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


class TestOversizedLogos(_AppTest):
    def setUp(self):
        super().setUp()
        self.use_logins("brand_lead")

    def test_an_oversized_logo_is_refused_when_saved(self):
        self.login("brand_lead")
        too_big = png(5000, 4000)
        for field in ("logo_light", "logo_dark", "doc_header_logo", "doc_footer_image"):
            res = self.client.put("/api/settings", json={field: too_big})
            self.assertEqual(res.status_code, 422, field)
            self.assertIn("no larger than 4000 × 4000 pixels", res.text)
        self.assertEqual(self.client.put("/api/settings", json={"logo_light": png(4000, 4000)}).status_code, 200)
        self.assertEqual(self.client.put("/api/settings", json={"logo_light": png(300, 100)}).status_code, 200)

    def test_an_imported_settings_file_cannot_bring_one_in(self):
        self.login("admin")
        bundle = self.client.get("/api/settings/bundle").json()
        bundle["branding"]["logo_light"] = png(5000, 4000)
        res = self.client.post("/api/settings/bundle", json={"bundle": bundle, "preview": False})
        self.assertGreaterEqual(res.status_code, 400)
        self.assertEqual(self.client.get("/api/settings").json()["logo_light"], "")

    def approved_bid(self):
        self.login("admin")
        rid = self.client.post("/api/rfps", json={"client_name": "Harbour Trust"}).json()["id"]
        sid = self.client.post(f"/api/rfps/{rid}/sections", json={"heading": "Approach"}).json()["id"]
        self.client.put(f"/api/rfps/{rid}/sections/{sid}", json={"final_content": "Our approach."})
        self.login("brand_lead")
        self.assertEqual(self.approve(rid, self.bid(rid)["content_version"]), 200)
        self.login("admin")
        return rid

    def test_a_big_logo_goes_into_the_pdf_shrunk(self):
        rid = self.approved_bid()
        self.assertEqual(self.client.put("/api/settings", json={"logo_light": png(4000, 2000)}).status_code, 200)
        pdf = self.client.get(f"/api/rfps/{rid}/export/pdf").content
        self.assertIn(b"/Width %d" % LOGO_PIXELS_IN_PDF, pdf)
        self.assertNotIn(b"/Width 4000", pdf)

    def test_a_pdf_is_still_made_when_an_oversized_image_got_in_another_way(self):
        # Saved before the check existed, or hidden inside an SVG: left out of the PDF, not unpacked.
        rid = self.approved_bid()
        huge = png(6000, 6000)
        for light, header in ((huge, huge), (svg_holding(huge), svg_holding(huge))):
            with sqlite3.connect(self.db_path) as conn:
                conn.execute("UPDATE settings SET logo_light = ?, doc_header_logo = ? WHERE id = 1", (light, header))
            res = self.client.get(f"/api/rfps/{rid}/export/pdf")
            self.assertEqual(res.status_code, 200, res.text[:200])
            self.assertTrue(res.content.startswith(b"%PDF"))

    def test_a_big_logo_is_shrunk_before_it_is_drawn_and_a_small_one_is_left_alone(self):
        big = pdf_logo(png(4000, 2000))
        with Image.open(big) as img:
            self.assertEqual(img.size, (LOGO_PIXELS_IN_PDF, LOGO_PIXELS_IN_PDF // 2))
        small = png(300, 100)
        self.assertEqual(pdf_logo(small).getvalue(), base64.b64decode(small.split(",", 1)[1]))
        self.assertIsNone(pdf_logo(png(6000, 6000)))
        self.assertIsNone(pdf_logo(svg_holding(small)))
