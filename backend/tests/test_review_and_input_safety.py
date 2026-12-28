"""Approvals cover what the reviewer read, bad input can't break shared pages, and a
misconfigured deployment fails closed.
"""

import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.database as app_db
import app.services.auth as auth_service
from app.main import app
from app.services.review import bid_content_version

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "StrongPassword123!"


class _AppTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = app_db.DATABASE_PATH
        self.db_path = str(Path(self._tmp.name) / "test.db")
        app_db.DATABASE_PATH = self.db_path
        app_db.init_db(self.db_path)
        self.client = TestClient(app, raise_server_exceptions=False)

    def tearDown(self):
        app_db.DATABASE_PATH = self._orig_db
        self._tmp.cleanup()

    def use_logins(self, *roles):
        """Switch on local logins and create <role>@ex.com for each role."""
        env = patch.dict(os.environ, {"AUTH_MODE": "local"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ALLOW_SELF_APPROVAL", None)
        self.client.post("/api/auth/bootstrap", json={"email": "admin@ex.com", "password": PASSWORD})
        for role in roles:
            res = self.client.post("/api/auth/users", json={"email": f"{role}@ex.com", "role": role, "password": PASSWORD})
            self.assertEqual(res.status_code, 201)

    def login(self, role):
        self.client.cookies.clear()
        res = self.client.post("/api/auth/login", json={"email": f"{role}@ex.com", "password": PASSWORD})
        self.assertEqual(res.status_code, 200)

    def bid(self, rid):
        return self.client.get(f"/api/rfps/{rid}").json()

    def approve(self, rid, version):
        body = {"approval_status": "approved"}
        if version is not None:
            body["content_version"] = version
        return self.client.post(f"/api/rfps/{rid}/approval", json=body).status_code


class TestApprovalCoversWhatWasRead(_AppTest):
    def _bid_ready_for_review(self):
        self.login("editor")
        rid = self.client.post("/api/rfps", json={"client_name": "Harbour Trust", "value": 10000}).json()["id"]
        sid = self.client.post(f"/api/rfps/{rid}/sections", json={"heading": "Price"}).json()["id"]
        self.client.put(f"/api/rfps/{rid}/sections/{sid}", json={"final_content": "Total 10,000"})
        line = self.client.post(f"/api/rfps/{rid}/pricing/lines", json={"description": "Build", "unit": "fixed", "master_amount": 10000}).json()["lines"][0]["id"]
        return rid, sid, line

    def test_approval_is_refused_when_the_bid_changed_after_it_was_opened(self):
        self.use_logins("editor", "viewer")
        rid, sid, line = self._bid_ready_for_review()
        edits = {
            "section text": lambda: self.client.put(f"/api/rfps/{rid}/sections/{sid}", json={"final_content": "Total 1,000"}),
            "price line": lambda: self.client.put(f"/api/rfps/{rid}/pricing/lines/{line}", json={"override_amount": 1}),
            "discount": lambda: self.client.put(f"/api/rfps/{rid}/pricing/settings", json={"discount_type": "percent", "discount_value": 90}),
            "client name": lambda: self.client.put(f"/api/rfps/{rid}", json={"client_name": "Someone Else"}),
            "submitted date": lambda: self.client.put(f"/api/rfps/{rid}", json={"date_submitted": "Price now half off"}),
            "new section": lambda: self.client.post(f"/api/rfps/{rid}/sections", json={"heading": "Extra"}),
        }
        for label, edit in edits.items():
            with self.subTest(edit=label):
                self.login("viewer")
                seen = self.bid(rid)["content_version"]
                self.login("editor")
                self.assertLess(edit().status_code, 300)
                self.login("viewer")
                self.assertEqual(self.approve(rid, seen), 409)
                self.assertNotEqual(self.bid(rid)["approval_status"], "approved")

        self.assertEqual(self.approve(rid, None), 422)
        self.assertEqual(self.approve(rid, self.bid(rid)["content_version"]), 200)
        self.assertEqual(self.bid(rid)["approval_status"], "approved")

    def test_every_detail_shown_to_clients_resets_an_approval(self):
        self.use_logins("editor", "viewer")
        rid, _, _ = self._bid_ready_for_review()
        for change in ({"client_name": "New"}, {"value": 2}, {"deadline": "2027-01-01"}, {"date_submitted": "2027-01-02"}, {"services": [1]}):
            with self.subTest(change=change):
                self.login("viewer")
                self.assertEqual(self.approve(rid, self.bid(rid)["content_version"]), 200)
                self.login("editor")
                self.assertEqual(self.client.put(f"/api/rfps/{rid}", json=change).status_code, 200)
                self.assertEqual(self.bid(rid)["approval_status"], "in_review")

    def test_an_edit_while_the_bid_is_loading_makes_its_version_out_of_date(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Before"}).json()["id"]

        def edit_straight_after(conn, rfp_id):
            version = bid_content_version(conn, rfp_id)
            with app_db.get_db_context() as other:
                other.execute("UPDATE rfps SET client_name = 'After' WHERE id = ?;", (rfp_id,))
            return version

        with patch("app.api.rfps.bid_content_version", side_effect=edit_straight_after):
            loaded = self.bid(rid)
        self.assertEqual(loaded["client_name"], "After")
        self.assertEqual(self.approve(rid, loaded["content_version"]), 409)

    def test_nobody_can_edit_between_the_version_check_and_the_approval(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Locked"}).json()["id"]
        seen = self.bid(rid)["content_version"]
        outcome = []

        def try_to_edit(conn, rfp_id):
            version = bid_content_version(conn, rfp_id)
            other = sqlite3.connect(self.db_path, timeout=0)
            try:
                other.execute("UPDATE rfps SET client_name = 'Swapped' WHERE id = ?;", (rfp_id,))
                other.commit()
                outcome.append("edited")
            except sqlite3.OperationalError as exc:
                outcome.append(str(exc))
            finally:
                other.close()
            return version

        with patch("app.api.rfp_extras.bid_content_version", side_effect=try_to_edit):
            self.assertEqual(self.approve(rid, seen), 200)
        self.assertEqual(outcome, ["database is locked"])
        self.assertEqual(self.bid(rid)["client_name"], "Locked")

    def test_the_person_who_created_a_bid_cannot_approve_it(self):
        self.use_logins("brand_lead", "viewer")
        self.login("brand_lead")
        created = self.client.post("/api/rfps", json={"client_name": "Mine", "raw_details": "## 1. Scope\nDo things"}).json()["id"]
        uploaded = self.client.post("/api/rfps/upload", json={"client_name": "Mine too"}).json()["rfp_id"]
        for rid in (created, uploaded):
            with self.subTest(rid=rid):
                self.login("brand_lead")
                version = self.bid(rid)["content_version"]
                self.assertEqual(self.approve(rid, version), 403)
                with patch.dict(os.environ, {"ALLOW_SELF_APPROVAL": "1"}):
                    self.assertEqual(self.approve(rid, version), 200)
                self.login("viewer")
                self.assertEqual(self.approve(rid, version), 200)

    def test_a_rejected_request_leaves_an_approved_bid_untouched(self):
        self.use_logins("editor", "viewer")
        rid, _, _ = self._bid_ready_for_review()
        self.login("viewer")
        self.assertEqual(self.approve(rid, self.bid(rid)["content_version"]), 200)
        self.login("editor")
        for services in (["not a real service"], [999999]):
            with self.subTest(services=services):
                res = self.client.put(f"/api/rfps/{rid}", json={"client_name": "Other Client", "value": 1, "services": services})
                self.assertGreaterEqual(res.status_code, 400)
                bid = self.bid(rid)
                self.assertEqual((bid["client_name"], bid["value"], bid["approval_status"]), ("Harbour Trust", 10000, "approved"))

    def test_a_price_edit_is_never_saved_without_the_editors_name(self):
        self.use_logins("editor", "viewer")
        rid, _, line = self._bid_ready_for_review()
        attempts = {
            "edit": lambda: self.client.put(f"/api/rfps/{rid}/pricing/lines/{line}", json={"override_amount": 1}),
            "add": lambda: self.client.post(f"/api/rfps/{rid}/pricing/lines", json={"description": "Free", "unit": "fixed"}),
            "delete": lambda: self.client.delete(f"/api/rfps/{rid}/pricing/lines/{line}"),
            "settings": lambda: self.client.put(f"/api/rfps/{rid}/pricing/settings", json={"discount_type": "percent", "discount_value": 90}),
            "apply": lambda: self.client.post(f"/api/rfps/{rid}/pricing/apply-to-section"),
        }
        before = self.bid(rid)["content_version"]
        for label, attempt in attempts.items():
            with self.subTest(change=label), patch("app.api.rfp_extras.record_rfp_contributor", side_effect=RuntimeError("stopped")):
                self.assertEqual(attempt().status_code, 500)
                self.assertEqual(self.bid(rid)["content_version"], before)


class TestBadInputCannotBreakSharedPages(_AppTest):
    def test_bid_details_are_checked_before_they_are_saved(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Good", "value": 5}).json()["id"]
        bad = (
            '{"value": "abc"}', '{"value": ""}', '{"value": NaN}', '{"value": 1e999}', '{"value": 1e300}', '{"value": [1]}',
            '{"deadline": 5}', '{"deadline": "2026"}', '{"date_submitted": "1e3"}', '{"deadline": {"a": 1}}',
            '{"client_name": null}', '{"client_name": " "}', '{"status": null}', '{"budget_notes": ["x"]}',
        )
        for body in bad:
            with self.subTest(body=body):
                res = self.client.put(f"/api/rfps/{rid}", content=body, headers={"content-type": "application/json"})
                self.assertEqual(res.status_code, 422)
                self.assertEqual(self.client.get("/api/rfps").status_code, 200)
        for path in ("/api/rfps", "/api/rfps/upload"):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, json={"client_name": "New", "deadline": 2026}).status_code, 422)
        self.assertEqual([r["client_name"] for r in self.client.get("/api/rfps").json()], ["Good"])

        ok = self.client.put(f"/api/rfps/{rid}", json={"value": "12.5", "deadline": "2026-03-31", "hubspot_deal_id": 123, "budget_notes": None})
        self.assertEqual(ok.status_code, 200)
        bid = self.bid(rid)
        self.assertEqual((bid["value"], bid["deadline"], bid["hubspot_deal_id"]), (12.5, "2026-03-31", "123"))

    def test_sections_are_checked_before_they_are_saved(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Good"}).json()["id"]
        sid = self.client.post(f"/api/rfps/{rid}/sections", json={"heading": "One"}).json()["id"]
        for body in ({"sort_order": "first"}, {"sort_order": None}, {"word_limit": "lots"}, {"heading": None}, {"confidence": "maybe"}, {"final_content": {"a": 1}}):
            with self.subTest(body=body):
                self.assertEqual(self.client.put(f"/api/rfps/{rid}/sections/{sid}", json=body).status_code, 422)
                self.assertEqual(self.client.get(f"/api/rfps/{rid}").status_code, 200)
        for body in ({"sort_order": "first"}, {"classification": "nonsense"}):
            with self.subTest(new=body):
                self.assertEqual(self.client.post(f"/api/rfps/{rid}/sections", json=body).status_code, 422)
        cleared = self.client.put(f"/api/rfps/{rid}/sections/{sid}", json={"word_limit": None, "draft_content": None, "classification": "Strategic Decision"})
        self.assertEqual((cleared.status_code, cleared.json()["classification"]), (200, "strategic_decision"))

    def test_absurd_prices_are_refused(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Good"}).json()["id"]
        for field in ("master_amount", "override_amount", "cost_rate", "quantity"):
            for amount in ("1e300", "1e999"):
                with self.subTest(field=field, amount=amount):
                    body = '{"description": "x", "unit": "fixed", "%s": %s}' % (field, amount)
                    res = self.client.post(f"/api/rfps/{rid}/pricing/lines", content=body, headers={"content-type": "application/json"})
                    self.assertEqual(res.status_code, 422)
                    self.assertEqual(self.client.get(f"/api/rfps/{rid}/pricing").status_code, 200)
        for path in ("/api/pricing",):
            res = self.client.post(path, content='{"description": "x", "unit": "fixed", "amount": 1e999}', headers={"content-type": "application/json"})
            self.assertEqual(res.status_code, 422)

        largest = {"description": "Largest", "unit": "fixed", "master_amount": 1e12, "quantity": 1e6, "line_discount_pct": 33.333}
        self.assertEqual(self.client.post(f"/api/rfps/{rid}/pricing/lines", json=largest).status_code, 201)

    def test_control_characters_do_not_stop_the_word_export(self):
        self.client.put("/api/settings", json={"doc_footer_text": "Foot\x00er"})
        rid = self.client.post("/api/rfps", json={"client_name": "Har\x0bbour", "services": ["Des\x01ign"]}).json()["id"]
        sid = self.client.post(f"/api/rfps/{rid}/sections", json={"heading": "Sco\x00pe"}).json()["id"]
        self.client.put(f"/api/rfps/{rid}/sections/{sid}", json={"final_content": "Page one\x0c| a |\x00\n|---|\n| b\x07 |"})
        res = self.client.get(f"/api/rfps/{rid}/export/docx")
        self.assertEqual(res.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(res.content)) as word:
            text = word.read("word/document.xml").decode("utf-8")
        self.assertIn("Harbour", text)
        self.assertIn("Scope", text)

    def test_long_service_names_and_extreme_weights_are_refused(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Good"}).json()["id"]
        self.assertEqual(self.client.put(f"/api/rfps/{rid}", json={"services": ["x" * 201]}).status_code, 422)
        with app_db.get_db_context() as conn:
            conn.execute("INSERT INTO services (name) VALUES (?);", ("y" * 500,))  # saved by an older version
        self.assertEqual(self.client.get("/api/services").status_code, 200)
        res = self.client.put("/api/settings", content='{"weight_won": 1e999}', headers={"content-type": "application/json"})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(self.client.get("/api/settings/bundle").status_code, 200)

    def test_config_import_skips_values_that_would_break_pages(self):
        before = self.client.get("/api/settings/bundle").json()
        bundle = (
            '{"schema_version": %s, "rag_weights": {"weight_won": 1e999}, "services": ["%s", "Import OK"], "price_items": ['
            '{"description": "Endless", "unit": "fixed", "amount": 1e999}, {"description": "Huge", "unit": "fixed", "amount": 1e300},'
            '{"description": "Fine", "unit": "fixed", "amount": 10}]}'
        ) % (json.dumps(before["schema_version"]), "q" * 500)
        res = self.client.post("/api/settings/bundle", content='{"preview": false, "bundle": %s}' % bundle, headers={"content-type": "application/json"})
        self.assertEqual((res.status_code, res.json()["applied"]), (200, True))
        after = self.client.get("/api/settings/bundle").json()
        self.assertEqual(after["rag_weights"], before["rag_weights"])
        added = {p["description"] for p in after["price_items"]} - {p["description"] for p in before["price_items"]}
        self.assertEqual(added, {"Fine"})
        self.assertEqual(set(after["services"]) - set(before["services"]), {"Import OK"})

    def test_rejected_input_is_not_repeated_in_the_error(self):
        res = self.client.post("/api/auth/login", json={"password": "hunter2-hunter2"})  # no email
        self.assertEqual(res.status_code, 422)
        self.assertNotIn("hunter2", res.text)

    def test_bad_values_saved_by_an_older_version_no_longer_break_the_list(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Old row"}).json()["id"]
        sid = self.client.post(f"/api/rfps/{rid}/sections", json={"heading": "One"}).json()["id"]
        with app_db.get_db_context() as conn:
            conn.execute("UPDATE rfps SET value = 'abc', deadline = 5, status = NULL WHERE id = ?;", (rid,))
            conn.execute("UPDATE rfp_sections SET sort_order = 'first', word_limit = 'lots' WHERE id = ?;", (sid,))
        listed = self.client.get("/api/rfps")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual((listed.json()[0]["value"], listed.json()[0]["deadline"], listed.json()[0]["status"]), (None, "5", "draft"))
        self.assertEqual(self.client.get(f"/api/rfps/{rid}").status_code, 200)


class TestDeploymentsFailClosed(_AppTest):
    def test_a_misspelt_auth_mode_never_switches_the_login_off(self):
        for mode in ("auth-0", "saml", "local1"):
            with self.subTest(mode=mode), patch.dict(os.environ, {"AUTH_MODE": mode}):
                self.assertEqual(self.client.get("/api/rfps").status_code, 500)
                with self.assertRaisesRegex(RuntimeError, "not recognised"):
                    with TestClient(app):
                        pass
                check = subprocess.run(
                    [sys.executable, str(ROOT / "scripts" / "preflight.py")],
                    env={**os.environ, "AUTH_MODE": mode, "DATA_DIR": self._tmp.name}, capture_output=True, text=True,
                )
                self.assertNotEqual(check.returncode, 0)
                self.assertRegex(check.stdout, r"FAIL.*AUTH_MODE")
        for unset in ("", " "):
            with self.subTest(unset=unset), patch.dict(os.environ, {"AUTH_MODE": unset}):
                self.assertEqual(self.client.get("/api/rfps").status_code, 200)

    def test_one_visitor_cannot_lock_out_another_behind_a_hosting_proxy(self):
        self.use_logins()
        fly = tomllib.loads((ROOT / "fly.toml").read_text())["env"]
        render = (ROOT / "render.yaml").read_text()
        hosts = {
            "Fly.io": (fly["CLIENT_IP_HEADER"], "Fly-Client-IP"),
            "Render": (re.search(r"key: CLIENT_IP_HEADER\s+value: (\S+)", render).group(1), "CF-Connecting-IP"),
            "Railway": ("X-Real-IP", "X-Real-IP"),
        }

        def attempt(header, ip, email, password, extra=None):
            self.client.cookies.clear()
            # Every visitor shares the last X-Forwarded-For address, as on Fly.io.
            headers = [("X-Forwarded-For", f"{ip}, 66.241.124.1")] + ([(header, extra)] if extra else []) + [(header, ip)]
            return self.client.post("/api/auth/login", json={"email": email, "password": password}, headers=headers).status_code

        for number, (host, (setting, header)) in enumerate(hosts.items(), start=1):
            with self.subTest(host=host), patch.dict(os.environ, {"TRUST_PROXY": "1", "CLIENT_IP_HEADER": setting}):
                attacker, visitor = f"203.0.113.{number}", f"198.51.100.{number}"
                # Sending the header yourself doesn't help: the host's own value comes last.
                codes = [attempt(header, attacker, f"nobody{number}-{i}@ex.com", "wrong", extra=f"10.0.0.{i}") for i in range(21)]
                self.assertEqual((codes[0], codes[-1]), (401, 429))
                self.assertEqual(attempt(header, visitor, "admin@ex.com", PASSWORD), 200)

    def _attempt(self, email, password, ip, device=None):
        """Sign in from `ip`; returns the status and the device cookie the browser then holds."""
        self.client.cookies.clear()
        if device:
            self.client.cookies.set("rfp_device", device)
        res = self.client.post("/api/auth/login", json={"email": email, "password": password}, headers={"X-Forwarded-For": ip})
        return res.status_code, res.cookies.get("rfp_device", device)

    def test_other_peoples_guesses_cannot_lock_someone_out_of_their_own_browser(self):
        self.use_logins("editor")
        os.environ["TRUST_PROXY"] = "1"
        self.addCleanup(os.environ.pop, "TRUST_PROXY", None)
        _, device = self._attempt("admin@ex.com", PASSWORD, "198.51.100.1")
        self.assertTrue(device)
        self.assertEqual([self._attempt("admin@ex.com", "wrong", f"203.0.113.{i % 30}")[0] for i in range(61)], [401] * 60 + [429])
        self.assertEqual(self._attempt("admin@ex.com", PASSWORD, "198.51.100.1")[0], 429)  # an unknown browser still waits
        self.assertEqual(self._attempt("admin@ex.com", PASSWORD, "198.51.100.1", "made-up")[0], 429)
        status, renewed = self._attempt("admin@ex.com", PASSWORD, "198.51.100.1", device)
        self.assertEqual(status, 200)
        self.assertNotEqual(renewed, device)
        self.assertEqual(self._attempt("admin@ex.com", PASSWORD, "198.51.100.1", device)[0], 429)  # replaced by the renewed one

        # It is not a way round the limits: it has its own, and only works for the person it was given to.
        self.assertEqual([self._attempt("admin@ex.com", "wrong", f"203.0.113.{i}", renewed)[0] for i in range(9)], [401] * 8 + [429])
        # For anyone else, the ordinary limits apply.
        self.assertEqual([self._attempt("editor@ex.com", "wrong", "192.0.2.1", renewed)[0] for i in range(9)], [401] * 8 + [429])

    def test_guessing_does_not_lock_the_owner_out_of_a_new_device(self):
        self.use_logins("editor")
        os.environ["TRUST_PROXY"] = "1"
        self.addCleanup(os.environ.pop, "TRUST_PROXY", None)
        self.assertEqual([self._attempt("editor@ex.com", "wrong", "203.0.113.1")[0] for _ in range(9)], [401] * 8 + [429])
        self.assertEqual([self._attempt("editor@ex.com", "wrong", "203.0.113.2")[0] for _ in range(3)], [401] * 2 + [429])
        # The account is now being guessed at, so a new connection gets two tries: enough for one typing mistake.
        self.assertEqual([self._attempt("editor@ex.com", "wrong", "203.0.113.3")[0] for _ in range(3)], [401] * 2 + [429])
        self.assertEqual(self._attempt("editor@ex.com", "typo", "198.51.100.1")[0], 401)
        self.assertEqual(self._attempt("editor@ex.com", PASSWORD, "198.51.100.1")[0], 200)
        # One IPv6 site can't collect two tries for each of its many networks.
        self.assertEqual([self._attempt("editor@ex.com", "wrong", f"2001:db8:1:{i}::1")[0] for i in range(3)], [401] * 2 + [429])

    def test_a_shared_browser_stays_known_to_everyone_who_uses_it(self):
        self.use_logins("editor")
        _, device = self._attempt("admin@ex.com", PASSWORD, "198.51.100.1")
        _, device = self._attempt("editor@ex.com", PASSWORD, "198.51.100.1", device)
        with app_db.get_db_context() as conn:
            known = conn.execute("SELECT COUNT(DISTINCT token_hash), COUNT(*) FROM known_devices WHERE token_hash = ?;", (auth_service._hash_token(device),)).fetchone()
            self.assertEqual(tuple(known), (1, 2))
            conn.execute("DELETE FROM users WHERE email = 'editor@ex.com';")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM known_devices WHERE token_hash = ?;", (auth_service._hash_token(device),)).fetchone()[0], 1)
        for _ in range(auth_service._MAX_DEVICES_PER_USER + 5):
            with app_db.get_db_context() as conn:
                auth_service.remember_device(conn, 1)
        with app_db.get_db_context() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM known_devices;").fetchone()[0], auth_service._MAX_DEVICES_PER_USER)

    def test_changing_address_on_one_connection_does_not_avoid_the_limit(self):
        self.use_logins()
        os.environ["TRUST_PROXY"] = "1"
        self.addCleanup(os.environ.pop, "TRUST_PROXY", None)
        same_connection = {
            "IPv6": lambda i: f"2001:db8:1:2::{i:x}",
            "IPv4 with ports": lambda i: f"203.0.113.7:{50000 + i}",
            "IPv4 written as IPv6": lambda i: "::ffff:203.0.113.8" if i % 2 else "203.0.113.8",
            "IPv6 with ports": lambda i: f"[2001:db8:9:2::{i:x}]:{50000 + i}",
        }
        for name, address in same_connection.items():
            with self.subTest(name):
                codes = [self._attempt(f"{name}-{i}@ex.com", "wrong", address(i))[0] for i in range(22)]
                self.assertEqual(codes, [401] * 20 + [429] * 2)
        self.assertEqual(self._attempt("admin@ex.com", PASSWORD, "2001:db8:1:3::1")[0], 200)  # the next connection along
        self.assertEqual(len(auth_service._address_groups("2001:db8:1:2::1")), 2)
        self.assertEqual(auth_service._address_groups("2001:db8:1:2::1")[1], auth_service._address_groups("2001:db8:1:ff::9")[1])
        self.assertEqual(auth_service._address_groups("unknown"), [("unknown", 20)])

    def test_heroku_style_hosts_start_in_production_mode(self):
        self.assertIn("APP_ENV=${APP_ENV:-production} ", (ROOT / "Procfile").read_text())

    def test_docker_images_leave_local_secrets_out(self):
        backend = (ROOT / "backend" / ".dockerignore").read_text().split()
        for name in (".env", ".env.*", "credentials.json", "token.json", "service-account*.json", "*.pem", "*.key", ".venv/"):
            self.assertIn(name, backend)
        self.assertIn(".env", (ROOT / "frontend" / ".dockerignore").read_text().split())


class TestInterfaceAuditFixes(_AppTest):
    def _bid_with_section(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Audit Client"}).json()["id"]
        section = {"heading": "About you", "original_text": "Tell us about your agency.", "classification": "boilerplate"}
        return rid, self.client.post(f"/api/rfps/{rid}/sections", json=section).json()["id"]

    def test_sample_drafts_stay_labelled_until_replaced(self):
        rid, sid = self._bid_with_section()
        url = f"/api/rfps/{rid}/sections/{sid}"
        with patch.dict(os.environ, {"MOCK_LLM": "1"}):
            self.assertEqual(self.client.post(f"{url}/generate").status_code, 200)

        def state():
            readiness = self.client.get(f"/api/rfps/{rid}/export/readiness").json()
            return self.bid(rid)["sections"][0]["draft_engine"], readiness["sample_text_count"]

        self.assertEqual(state(), ("mock", 1))
        self.client.put(url, json={"final_content": "Our own words."})
        self.assertEqual(state(), ("mock", 0))
        self.client.put(url, json={"final_content": "", "draft_content": "Typed by a person."})
        self.assertEqual(state(), ("", 0))

    def test_older_databases_gain_the_draft_engine(self):
        old = str(Path(self._tmp.name) / "old.db")
        app_db.init_db(old)
        conn = sqlite3.connect(old)
        for column in ("draft_engine", "draft_model"):
            conn.execute(f"ALTER TABLE rfp_sections DROP COLUMN {column};")
        conn.commit()
        conn.close()
        app_db.init_db(old)
        conn = sqlite3.connect(old)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(rfp_sections);")}
        conn.close()
        self.assertLessEqual({"draft_engine", "draft_model"}, columns)

    def test_readiness_says_when_export_needs_approval(self):
        rid, _ = self._bid_with_section()
        url = f"/api/rfps/{rid}/export/readiness"
        self.assertIs(self.client.get(url).json()["approval_required_for_export"], False)
        with patch.dict(os.environ, {"REQUIRE_APPROVAL_TO_EXPORT": "1"}):
            self.assertIs(self.client.get(url).json()["approval_required_for_export"], True)

    def test_uploaded_document_keeps_its_details(self):
        details = {"client_nameable": "false", "sector": "Health", "key_metrics": "+40%", "accreditation_expiry": "2030-01-31"}
        upload = {"files": {"file": ("secret.txt", b"We rebuilt their patient portal.", "text/plain")}}
        res = self.client.post("/api/kb/upload", data={"title": "Secret client", "type": "case_study", **details}, **upload)
        self.assertEqual(res.status_code, 201, res.text)
        doc = self.client.get(f"/api/kb/{res.json()['id']}").json()
        self.assertEqual({k: doc[k] for k in details}, {**details, "client_nameable": False})
        res = self.client.post("/api/kb/upload", data={"title": "x", "sector": "s" * 121}, **upload)
        self.assertEqual(res.status_code, 422)

    def test_exports_do_not_print_rules_as_dashes(self):
        from docx import Document
        from app.services.docx_export import _append_markdown_to_doc
        from app.services.export import _parse_markdown_body

        doc = Document()
        _append_markdown_to_doc(doc, "Before\n\n---\n\nAfter")
        self.assertEqual([p.text for p in doc.paragraphs], ["Before", "", "After"])
        self.assertIn("w:pBdr", doc.paragraphs[1]._p.xml)
        self.assertEqual(_parse_markdown_body("Before\n---\nAfter", 1)[0].split(), ["Before", "After"])

    def test_uptime_monitors_may_use_head(self):
        self.assertEqual(self.client.head("/api/health").status_code, 200)

    def test_browsers_do_not_store_bid_data(self):
        self.assertEqual(self.client.get("/api/rfps").headers["cache-control"], "no-store")


if __name__ == "__main__":
    unittest.main()
