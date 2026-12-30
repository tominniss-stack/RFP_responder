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
from app.password_gate import PLACES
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

    def test_viewer_cannot_buffer_more_than_64kb(self):
        self.use_logins()
        self.client.post("/api/auth/users", json={"email": "v@ex.com", "role": "viewer", "password": PASSWORD})
        viewer = TestClient(app, raise_server_exceptions=False)
        self.assertEqual(viewer.post("/api/auth/login", json={"email": "v@ex.com", "password": PASSWORD}).status_code, 200)
        self.assertEqual(self.send(MAX_SIGNED_OUT_BODY_BYTES + 1, client=viewer, path="/api/rfps"), 413)


class TestPass4SecurityHardening(_AppTest):
    def test_malformed_referer_rejected_by_csrf(self):
        self.use_logins()
        with patch("app.main._IS_PROD", True):
            for bad_ref in ("about:blank", "not-a-url", "javascript:alert(1)"):
                r = self.client.post("/api/services", json={"name": f"Bad-{bad_ref}"}, headers={"Referer": bad_ref})
                self.assertEqual(r.status_code, 403, bad_ref)

    def test_oidc_rejects_empty_sub_and_marks_non_true_email_verified(self):
        import base64
        from cryptography.hazmat.primitives.asymmetric import rsa, padding
        from cryptography.hazmat.primitives import hashes

        priv = rsa.generate_private_key(65537, 2048)
        pn = priv.public_key().public_numbers()
        b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")
        jwk = {"kty": "RSA", "kid": "k1", "n": b64(pn.n.to_bytes((pn.n.bit_length() + 7) // 8, "big")), "e": b64(pn.e.to_bytes((pn.e.bit_length() + 7) // 8, "big"))}
        hdr = b64(json.dumps({"alg": "RS256", "kid": "k1"}).encode())
        pld = b64(json.dumps({"iss": "https://demo.eu.auth0.com/", "aud": "api", "exp": time.time() + 300, "sub": "   "}).encode())
        sig = b64(priv.sign(f"{hdr}.{pld}".encode(), padding.PKCS1v15(), hashes.SHA256()))
        with patch.dict(os.environ, {"AUTH0_DOMAIN": "demo.eu.auth0.com", "AUTH0_AUDIENCE": "api"}):
            with self.assertRaises(HTTPException) as ctx:
                auth_service.verify_oidc_jwt(f"{hdr}.{pld}.{sig}", "auth0", jwks_override=[jwk])
            self.assertEqual(ctx.exception.status_code, 401)

        with patch.dict(os.environ, {"AUTH_MODE": "auth0"}), patch.object(
            auth_service, "verify_oidc_jwt", return_value={"sub": "auth0|u1", "email": "u@co.uk", "email_verified": 0, "role": "viewer"}
        ):
            r = self.client.get("/api/auth/status", headers={"Authorization": "Bearer tok"})
            self.assertEqual(r.json()["user"]["email"], "u@co.uk (unverified)")

    def test_bid_content_version_tracks_original_text_and_local_only(self):
        self.use_logins()
        rid = self.client.post("/api/rfps", json={"client_name": "Client"}).json()["id"]
        sid = self.client.post(f"/api/rfps/{rid}/sections", json={"heading": "Q1", "original_text": "Ask A"}).json()["id"]
        v1 = self.bid(rid)["content_version"]
        self.client.patch(f"/api/rfps/{rid}/sections/{sid}", json={"original_text": "Ask B"})
        v2 = self.bid(rid)["content_version"]
        self.assertNotEqual(v1, v2)
        self.client.put(f"/api/rfps/{rid}", json={"local_only": True})
        v3 = self.bid(rid)["content_version"]
        self.assertNotEqual(v2, v3)

    def test_bundle_import_ignores_boolean_numeric_fields(self):
        self.use_logins()
        r = self.client.post(
            "/api/settings/bundle",
            json={
                "bundle": {
                    "schema_version": 1,
                    "rag_weights": {"weight_won": True, "weight_lost": False},
                    "price_items": [{"description": "Bool Fee", "unit": "fixed", "amount": True}],
                },
                "preview": True,
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["counts"]["price_items_added"], 0)
        self.assertEqual(r.json()["counts"]["settings_fields"], 0)

    def test_auth_helper_routes_rate_limit_by_ip(self):
        self.use_logins()
        with patch.dict(os.environ, {"ENFORCE_RATE_LIMIT": "1", "RESET_CHECK_RATE_LIMIT_PER_5M": "1", "RESET_RATE_LIMIT_PER_5M": "1"}):
            r1 = self.client.post("/api/auth/password-reset/check", json={"token": "x" * 30})
            r2 = self.client.post("/api/auth/password-reset/check", json={"token": "x" * 30})
            self.assertEqual((r1.status_code, r2.status_code), (400, 429))
            p1 = self.client.post("/api/auth/password-reset", json={"token": "x" * 30, "password": PASSWORD})
            p2 = self.client.post("/api/auth/password-reset", json={"token": "x" * 30, "password": PASSWORD})
            self.assertEqual((p1.status_code, p2.status_code), (400, 429))

    def test_scrypt_saturation_returns_503(self):
        fake_sem = threading.BoundedSemaphore(1)
        fake_sem.acquire()
        try:
            with patch.object(auth_service, "_SCRYPT_SEMAPHORE", fake_sem), patch.object(
                fake_sem, "acquire", return_value=False
            ):
                with self.assertRaises(HTTPException) as ctx:
                    auth_service.hash_password(PASSWORD)
                self.assertEqual(ctx.exception.status_code, 503)
        finally:
            fake_sem.release()


class TestBusySignIn(_AppTest):
    def _busy(self):
        """Every place for checking a password is taken, by somebody else's sign-ins."""

        class Full:
            def acquire(self, timeout=None):
                return False

        return patch.object(auth_service, "_SCRYPT_SEMAPHORE", Full())

    def test_a_busy_sign_in_does_not_count_as_a_wrong_password(self):
        self.use_logins("editor")
        self.client.cookies.clear()
        sign_in = lambda: self.client.post("/api/auth/login", json={"email": "editor@ex.com", "password": PASSWORD}).status_code
        with self._busy():
            replies = [sign_in() for _ in range(9)]
        self.assertEqual(replies, [503] * 9)
        self.assertEqual(sign_in(), 200)

    def test_a_busy_password_change_does_not_count_either(self):
        self.use_logins("editor")
        self.login("editor")
        change = lambda: self.client.post(
            "/api/auth/password", json={"current_password": PASSWORD, "new_password": "copper violin harbour"}
        ).status_code
        with self._busy():
            replies = [change() for _ in range(9)]
        self.assertEqual(replies, [503] * 9)
        self.assertEqual(change(), 200)

    def test_people_who_are_signed_in_can_carry_on_during_a_flood_of_sign_ins(self):
        import httpx

        self.use_logins()
        self.login("admin")
        cookies = dict(self.client.cookies)

        def slow_scrypt(*args, **kwargs):
            time.sleep(0.4)
            return bytes(32)

        async def scenario():
            transport = httpx.ASGITransport(app=app, client=("192.0.2.1", 1234))
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver", cookies=cookies) as client:
                async def attacker(i):
                    res = await client.post(
                        "/api/auth/login",
                        json={"email": f"n{i}@x.test", "password": "wrong one"},
                        headers={"X-Forwarded-For": f"203.0.113.{i}"},
                    )
                    return res.status_code

                flood = [asyncio.create_task(attacker(i)) for i in range(1, 121)]
                await asyncio.sleep(0.5)
                started = time.monotonic()
                pages = [(await client.get(path)).status_code for path in ("/api/health", "/api/rfps", "/api/auth/status")]
                waited = time.monotonic() - started
                replies = await asyncio.gather(*flood)
                return pages, waited, replies

        with patch.dict(os.environ, {"TRUST_PROXY": "1"}), patch.object(auth_service.hashlib, "scrypt", slow_scrypt):
            pages, waited, replies = asyncio.run(scenario())
        self.assertEqual(pages, [200, 200, 200])
        self.assertLess(waited, 1.5)
        self.assertEqual(set(replies), {401, 503})
        self.assertGreaterEqual(replies.count(401), PLACES)
