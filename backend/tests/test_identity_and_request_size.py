"""People keep one identity whatever their email address says, somebody is always left in charge,
and nobody can fill the memory without signing in."""

import asyncio
import json
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import app.database as app_db
import app.services.auth as auth_service
from app.api.auth import delete_user
from app.body_limit import MAX_BODY_BYTES, MAX_SIGNED_OUT_BODY_BYTES
from app.main import app
from tests.test_review_and_input_safety import PASSWORD, _AppTest


class TestCompanySignIn(_AppTest):
    """The token's signature is checked elsewhere. These start from what a genuine token says."""

    def setUp(self):
        super().setUp()
        for patcher in (
            patch.dict(os.environ, {"AUTH_MODE": "auth0"}),
            patch.object(auth_service, "verify_oidc_jwt", lambda token, mode: json.loads(bytes.fromhex(token))),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("ALLOW_SELF_APPROVAL", None)

    def ask(self, method, path, body=None, **claims):
        token = json.dumps(claims).encode().hex()
        return self.client.request(method, path, json=body, headers={"Authorization": f"Bearer {token}"})

    def approve(self, rid, **claims):
        version = self.ask("GET", f"/api/rfps/{rid}", **claims).json()["content_version"]
        return self.ask("POST", f"/api/rfps/{rid}/approval", {"approval_status": "approved", "content_version": version}, **claims).status_code

    def test_a_new_email_address_does_not_let_you_approve_your_own_bid(self):
        sam = {"sub": "Auth0|Sam", "email": "sam@corp.example", "role": "brand_lead"}
        renamed = {**sam, "email": "sam.new@corp.example"}
        rid = self.ask("POST", "/api/rfps", {"client_name": "Client"}, **sam).json()["id"]
        self.assertEqual(self.approve(rid, **sam), 403)
        self.assertEqual(self.approve(rid, **renamed), 403)
        self.assertEqual(self.approve(rid, **{**renamed, "email_verified": False}), 403)
        self.assertEqual(self.approve(rid, sub="auth0|lee", email="lee@corp.example", role="viewer"), 200)

    def test_editing_a_section_counts_too(self):
        owner = {"sub": "auth0|owner", "email": "owner@corp.example", "role": "editor"}
        sam = {"sub": "auth0|sam", "email": "sam@corp.example", "role": "brand_lead"}
        rid = self.ask("POST", "/api/rfps", {"client_name": "Client"}, **owner).json()["id"]
        sid = self.ask("POST", f"/api/rfps/{rid}/sections", {"heading": "Approach"}, **owner).json()["id"]
        self.assertEqual(self.ask("PATCH", f"/api/rfps/{rid}/sections/{sid}", {"final_content": "Ours"}, **sam).status_code, 200)
        self.assertEqual(self.approve(rid, **{**sam, "email": "other@corp.example"}), 403)

    def test_an_unverified_address_is_never_shown_as_if_it_were_real(self):
        pretender = {"sub": "auth0|x", "email": "boss@corp.example", "email_verified": False, "role": "viewer"}
        boss = {"sub": "auth0|boss", "email": "boss@corp.example", "email_verified": True, "role": "viewer"}
        rid = self.ask("POST", "/api/rfps", {"client_name": "Client"}, sub="auth0|e", email="e@corp.example", role="editor").json()["id"]
        self.assertEqual(self.ask("GET", "/api/auth/status", **pretender).json()["user"]["email"], "boss@corp.example (unverified)")
        self.assertEqual(self.ask("GET", "/api/auth/status", **boss).json()["user"]["email"], "boss@corp.example")
        self.assertEqual(self.approve(rid, **pretender), 200)
        self.assertEqual(self.ask("GET", f"/api/rfps/{rid}", **boss).json()["approved_by"], "boss@corp.example (unverified)")


class _SlowConnection(sqlite3.Connection):
    """Pauses after counting administrators, so two deletions always overlap."""

    def execute(self, sql, *args):
        result = super().execute(sql, *args)
        if "COUNT(*) FROM users" in sql:
            time.sleep(0.3)
        return result


class TestLastAdministrator(_AppTest):
    def test_two_administrators_removing_each_other_leaves_one(self):
        self.use_logins()
        self.client.post("/api/auth/users", json={"email": "second@ex.com", "role": "admin", "password": PASSWORD})
        first, second = (u["id"] for u in self.client.get("/api/auth/users").json())

        def remove(who, target):
            conn = sqlite3.connect(self.db_path, timeout=10, factory=_SlowConnection)
            conn.row_factory = sqlite3.Row
            try:
                delete_user(target, auth_service.Principal(who, "x@ex.com", "", "admin", "local"), conn)
                return 204
            except HTTPException as exc:
                return exc.status_code
            finally:
                conn.close()

        with ThreadPoolExecutor(2) as pool:
            replies = sorted(pool.map(remove, (first, second), (second, first)))
        self.assertEqual(replies, [204, 400])
        with app_db.get_db_context() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin';").fetchone()[0], 1)


class TestRequestSize(_AppTest):
    def send(self, size, *, chunked=False, client=None, path="/api/auth/login"):
        body = b'{"email":"' + b"a" * (size - 12) + b'"}'
        parts = (body[i:i + 65536] for i in range(0, len(body), 65536)) if chunked else body
        return (client or self.client).post(path, content=parts, headers={"Content-Type": "application/json"}).status_code

    def test_signed_out_requests_must_be_small(self):
        self.use_logins()
        stranger = TestClient(app, raise_server_exceptions=False)
        forged = TestClient(app, raise_server_exceptions=False, cookies={auth_service.SESSION_COOKIE_NAME: "made-up"})
        for chunked in (False, True):
            for path in ("/api/auth/login", "/api/rfps", "/api/rfps/upload", "/api/settings"):
                self.assertEqual(self.send(MAX_SIGNED_OUT_BODY_BYTES + 1, chunked=chunked, client=stranger, path=path), 401, path)
                self.assertEqual(self.send(MAX_BODY_BYTES + 1, chunked=chunked, client=self.client, path=path), 413, path)
            self.assertEqual(self.send(MAX_SIGNED_OUT_BODY_BYTES + 1, chunked=chunked, client=forged), 401)
            self.assertEqual(self.send(MAX_SIGNED_OUT_BODY_BYTES, chunked=chunked, client=stranger), 422)  # read, then refused as not an address

    def test_signed_in_people_can_still_send_long_text(self):
        self.use_logins()
        text = "A long answer. " * 200_000  # 3 MB
        rid = self.client.post("/api/rfps", json={"client_name": "Client", "raw_details": text}).json()["id"]
        self.assertEqual(self.bid(rid)["raw_details"], text)

    def test_a_large_request_is_dropped_before_it_has_all_arrived(self):
        self.use_logins()
        for headers, most in (([(b"transfer-encoding", b"chunked")], 2), ([(b"content-length", b"99999999")], 0)):
            asked, replies = [], []

            async def receive():
                asked.append(1)
                return {"type": "http.request", "body": b"a" * 60_000, "more_body": True}

            async def send(message):
                replies.append(message)

            scope = {
                "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
                "path": "/api/auth/login", "raw_path": b"/api/auth/login", "query_string": b"", "root_path": "",
                "headers": [(b"host", b"testserver"), (b"content-type", b"application/json"), *headers],
                "client": ("203.0.113.9", 1), "server": ("testserver", 80), "app": app, "state": {},
            }
            asyncio.run(app(scope, receive, send))
            self.assertIn(replies[0]["status"], (401, 413))
            self.assertLessEqual(len(asked), most)
            self.assertIn(b"x-content-type-options", dict(replies[0]["headers"]))

    def test_only_a_few_threads_ever_check_passwords(self):
        """Linux keeps the memory each thread used, so it isn't enough to limit how many run at once."""
        used = set()

        def slow(*args, **kwargs):
            used.add(threading.get_ident())
            time.sleep(0.02)
            return bytes(32)

        with patch.object(auth_service.hashlib, "scrypt", slow), ThreadPoolExecutor(16) as pool:
            list(pool.map(auth_service.hash_password, ["copper violin harbour"] * 16))
        self.assertLessEqual(len(used), 4)
