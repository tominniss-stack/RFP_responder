"""Uploads are read in a limited process of their own.

A few KB of PDF or Word can be built to unpack into gigabytes. Before, reading one froze the
app for everyone and could use all its memory until it was killed.
"""

import asyncio
import io
import os
import sys
import time
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import docx

import app.services.ingestion as ingestion
from app.main import app
from tests.test_review_and_input_safety import _AppTest


def expanding_pdf(megabytes):
    """A small PDF whose one page unpacks into `megabytes` MB of drawing commands."""
    squeeze = zlib.compressobj(9)
    chunk = b"0 0 m\n" * (1024 * 1024 // 6)
    stream = b"".join(squeeze.compress(chunk) for _ in range(megabytes)) + squeeze.flush()
    parts = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out, places = bytearray(b"%PDF-1.4\n"), []
    for number, part in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj\n" % number + part + b"\nendobj\n"
    table = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(parts) + 1)
    out += b"".join(b"%010d 00000 n \n" % place for place in places)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(parts) + 1, table)
    return bytes(out)


def word_file(text="1. Scope\n\nPlease describe your approach to accessibility."):
    document = docx.Document()
    for paragraph in text.split("\n\n"):
        document.add_paragraph(paragraph)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


class Full:
    def acquire(self, timeout=None):
        return False


class TestReadingUploads(_AppTest):
    def setUp(self):
        super().setUp()
        self.use_logins("editor")
        self.login("editor")

    def upload(self, name, data, route="/api/rfps/upload"):
        form = {"client_name": "Client"} if route == "/api/rfps/upload" else {"title": "Case study"}
        return self.client.post(route, data=form, files={"file": (name, data, "application/octet-stream")})

    def test_normal_documents_are_still_read(self):
        from reportlab.pdfgen import canvas

        buf = io.BytesIO()
        page = canvas.Canvas(buf)
        page.drawString(72, 720, "1. Scope - please describe your approach to accessibility.")
        page.save()
        for route in ("/api/rfps/upload", "/api/kb/upload"):
            for name, data in (("brief.pdf", buf.getvalue()), ("brief.docx", word_file())):
                res = self.upload(name, data, route)
                self.assertEqual(res.status_code, 201, (route, name, res.text))
        self.assertIn("accessibility", self.client.get("/api/kb").text)

    def test_a_broken_file_still_gets_its_own_reason(self):
        res = self.upload("brief.docx", b"not really a Word file")
        self.assertEqual(res.status_code, 400)
        self.assertIn("Corrupted or invalid DOCX archive", res.json()["detail"])

    def test_a_file_that_takes_too_long_is_refused_politely(self):
        for route in ("/api/rfps/upload", "/api/kb/upload"):
            started = time.monotonic()
            with patch.object(ingestion, "READ_TIMEOUT_SECONDS", 1):
                res = self.upload("brief.pdf", expanding_pdf(40), route)
            self.assertEqual(res.status_code, 400, route)
            self.assertIn("too large or complex", res.json()["detail"])
            self.assertLess(time.monotonic() - started, 10)

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux can cap a process's memory")
    def test_a_file_that_needs_too_much_memory_is_refused_politely(self):
        with patch.object(ingestion, "READ_MEMORY_MB", 250):
            res = self.upload("brief.pdf", expanding_pdf(400))
        self.assertEqual(res.status_code, 400)
        self.assertIn("too large or complex", res.json()["detail"])

    def test_when_every_reader_is_busy_people_are_asked_to_try_again(self):
        with patch.object(ingestion, "_READ_PLACES", Full()):
            for route in ("/api/rfps/upload", "/api/kb/upload"):
                res = self.upload("brief.docx", word_file(), route)
                self.assertEqual(res.status_code, 503, route)
                self.assertEqual(res.headers.get("retry-after"), "30")
                self.assertIn("try again", res.json()["detail"])

    def test_the_reader_never_sees_the_apps_keys(self):
        seen = {}
        real_run = ingestion.subprocess.run

        def run(*args, **kwargs):
            seen.update(kwargs["env"])
            return real_run(*args, **kwargs)

        with patch.dict(os.environ, {"ENCRYPTION_KEY": "k" * 44, "CLAUDE_API_KEY": "sk-test"}), \
                patch.object(ingestion.subprocess, "run", run):
            self.assertEqual(self.upload("brief.docx", word_file()).status_code, 201)
        self.assertEqual(set(seen), {"PATH", "LANG"})

    def test_other_people_carry_on_while_a_file_is_read(self):
        import httpx

        cookies = dict(self.client.cookies)
        heavy = expanding_pdf(40)

        async def scenario(route, form):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver", cookies=cookies) as client:
                started = time.monotonic()
                upload = asyncio.create_task(
                    client.post(route, data=form, files={"file": ("brief.pdf", heavy, "application/pdf")})
                )
                await asyncio.sleep(0.5)
                pages = [(await client.get(path)).status_code for path in ("/api/health", "/api/rfps", "/api/auth/status")]
                waited, still_reading = time.monotonic() - started, not upload.done()
                return pages, waited, still_reading, (await upload).status_code

        for route, form in (("/api/rfps/upload", {"client_name": "Client"}), ("/api/kb/upload", {"title": "Case study"})):
            with patch.object(ingestion, "READ_TIMEOUT_SECONDS", 3):
                pages, waited, still_reading, uploaded = asyncio.run(scenario(route, form))
            self.assertEqual(pages, [200, 200, 200], route)
            self.assertLess(waited, 1.5, route)
            self.assertTrue(still_reading, route)
            self.assertEqual(uploaded, 400, route)

    def test_a_reader_that_hangs_is_stopped(self):
        hang = Path(self._tmp.name) / "hang.py"
        hang.write_text("import time\ntime.sleep(60)\n")  # waits without using the processor
        started = time.monotonic()
        with patch.object(ingestion, "_READER", hang), patch.object(ingestion, "READ_TIMEOUT_SECONDS", 1):
            res = self.upload("brief.docx", word_file())
        self.assertEqual(res.status_code, 400)
        self.assertIn("too large or complex", res.json()["detail"])
        self.assertLess(time.monotonic() - started, 10)


class TestRunningOutOfMemory(unittest.TestCase):
    def test_it_is_reported_even_when_the_pdf_library_wraps_it(self):
        from pdfplumber.utils.exceptions import PdfminerException
        from reportlab.pdfgen import canvas
        import pdfplumber.page

        buf = io.BytesIO()
        doc = canvas.Canvas(buf)
        doc.drawString(72, 720, "1. Scope")
        doc.save()

        def no_memory(page, *args, **kwargs):
            try:
                raise MemoryError("Unable to allocate output buffer.")
            except MemoryError as exc:
                raise PdfminerException(exc)

        for part in ("find_tables", "extract_text"):
            with patch.object(pdfplumber.page.Page, part, no_memory):
                with self.assertRaises(ValueError) as caught:
                    ingestion.extract_from_pdf(buf.getvalue())
            self.assertIn("too large or complex", str(caught.exception), part)

    def test_other_problems_are_not_mistaken_for_it(self):
        self.assertFalse(ingestion._out_of_memory(ValueError("bad table")))
        self.assertTrue(ingestion._out_of_memory(RuntimeError(MemoryError())))


class TestPdfPagesAreLetGo(unittest.TestCase):
    def test_each_page_is_freed_once_read(self):
        from reportlab.pdfgen import canvas

        buf = io.BytesIO()
        doc = canvas.Canvas(buf)
        for number in range(3):
            doc.drawString(72, 720, f"{number + 1}. Requirement {number + 1}")
            doc.showPage()
        doc.save()
        events = []
        import pdfplumber.page

        real_close, real_tables = pdfplumber.page.Page.close, pdfplumber.page.Page.find_tables

        def close(page):
            events.append(("freed", page.page_number))
            real_close(page)

        def find_tables(page, *args, **kwargs):
            events.append(("read", page.page_number))
            return real_tables(page, *args, **kwargs)

        with patch.object(pdfplumber.page.Page, "close", close), \
                patch.object(pdfplumber.page.Page, "find_tables", find_tables):
            text = ingestion.extract_from_pdf(buf.getvalue())
        self.assertIn("Requirement 3", text)
        for number in (1, 2):
            self.assertLess(events.index(("freed", number)), events.index(("read", number + 1)))
