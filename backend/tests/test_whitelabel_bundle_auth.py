"""Unit tests for white-label branding, config bundles, encryption at rest,
multi-provider dispatch/discovery, local auth, OIDC JWT verification, RBAC, and audit log.
"""

import base64
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

import app.database as app_db
from app.main import app
from app.services.auth import verify_oidc_jwt
from app.services.crypto import ENC_PREFIX, decrypt_secret, encrypt_secret


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_rs256(priv_key, header: dict, claims: dict) -> str:
    h = _b64url(json.dumps(header).encode("utf-8"))
    p = _b64url(json.dumps(claims).encode("utf-8"))
    signing_input = f"{h}.{p}".encode("ascii")
    sig = priv_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{h}.{p}.{_b64url(sig)}"


def _pub_to_jwk(pub_key, kid: str = "test-kid") -> dict:
    nums = pub_key.public_numbers()
    n_bytes = nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big")
    e_bytes = nums.e.to_bytes((nums.e.bit_length() + 7) // 8, "big")
    return {"kty": "RSA", "kid": kid, "use": "sig", "alg": "RS256", "n": _b64url(n_bytes), "e": _b64url(e_bytes)}


class TestWhitelabelBundleAuth(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db = app_db.DATABASE_PATH
        self._db_path = str(Path(self._tmp.name) / "test.db")
        app_db.DATABASE_PATH = self._db_path
        app_db.init_db(self._db_path)
        self.client = TestClient(app)

    def tearDown(self):
        app_db.DATABASE_PATH = self._orig_db
        self._tmp.cleanup()

    def test_branding_validation_and_persistence(self):
        svg_logo = "data:image/svg+xml;base64," + base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'/>").decode()
        res = self.client.put("/api/settings", json={
            "agency_name": "Meridian Systems",
            "product_tagline": "Engineering Proposals",
            "surface_tone": "slate",
            "font_preset": "plex",
            "radius_preset": "soft",
            "accent_color": "#1d4ed8",
            "danger_color": "#b91c1c",
            "logo_light": svg_logo,
            "trial_mode": False,
            "setup_completed": True,
        })
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["agency_name"], "Meridian Systems")
        self.assertEqual(data["surface_tone"], "slate")
        self.assertEqual(data["font_preset"], "plex")
        self.assertEqual(data["radius_preset"], "soft")
        self.assertEqual(data["accent_color"], "#1D4ED8")
        self.assertFalse(data["trial_mode"])
        self.assertTrue(data["setup_completed"])

        # Reject invalid hex
        bad_hex = self.client.put("/api/settings", json={"accent_color": "red"})
        self.assertEqual(bad_hex.status_code, 422)

        # Reject unsafe logo URI
        bad_logo = self.client.put("/api/settings", json={"logo_light": "javascript:alert(1)"})
        self.assertEqual(bad_logo.status_code, 422)

    def test_config_bundle_excludes_secrets_and_previews_diff(self):
        self.client.put("/api/settings", json={
            "claude_api_key": "sk-ant-real-secret-9999",
            "gemini_api_key": "AIzaRealSecret8888",
            "agency_name": "Export Source Ltd",
        })
        export_res = self.client.get("/api/settings/bundle")
        self.assertEqual(export_res.status_code, 200)
        bundle = export_res.json()
        raw_text = json.dumps(bundle)
        self.assertEqual(bundle["schema_version"], 1)
        self.assertNotIn("sk-ant-real-secret", raw_text)
        self.assertNotIn("AIzaRealSecret", raw_text)
        self.assertNotIn("claude_api_key", raw_text)
        self.assertEqual(bundle["branding"]["agency_name"], "Export Source Ltd")

        # Mutate bundle, try injecting a secret key, preview first
        bundle["branding"]["agency_name"] = "Imported Co"
        bundle["branding"]["surface_tone"] = "parchment"
        bundle["claude_api_key"] = "EVIL_OVERWRITE"
        bundle["services"].append("Cyber Security Advisory")
        bundle["price_items"].append({
            "description": "Penetration Test Sprint",
            "unit": "fixed",
            "amount": 9500,
            "service_name": "Cyber Security Advisory",
        })
        bundle["boilerplate_docs"].append({
            "type": "boilerplate",
            "title": "Imported Co Security Statement",
            "content": "ISO 27001 certified.",
            "outcome": "n/a",
            "services": ["Cyber Security Advisory"],
        })

        preview = self.client.post("/api/settings/bundle", json={"bundle": bundle, "preview": True})
        self.assertEqual(preview.status_code, 200)
        p_data = preview.json()
        self.assertTrue(p_data["preview"])
        self.assertFalse(p_data["applied"])
        self.assertEqual(self.client.get("/api/settings").json()["agency_name"], "Export Source Ltd")

        # Now apply atomically
        applied = self.client.post("/api/settings/bundle", json={"bundle": bundle, "preview": False})
        self.assertEqual(applied.status_code, 200)
        self.assertTrue(applied.json()["applied"])
        after = self.client.get("/api/settings").json()
        self.assertEqual(after["agency_name"], "Imported Co")
        self.assertEqual(after["surface_tone"], "parchment")
        # Original secret untouched (ends in 9999)
        self.assertEqual(after["claude_api_key"], "••••9999")
        # New service and price item added
        self.assertIn("Cyber Security Advisory", [s["name"] for s in self.client.get("/api/services").json()])

    def test_encryption_at_rest_roundtrip(self):
        key = Fernet.generate_key().decode("utf-8")
        with patch.dict(os.environ, {"ENCRYPTION_KEY": key}):
            enc = encrypt_secret("AIzaSecretToken1234")
            self.assertTrue(enc.startswith(ENC_PREFIX))
            self.assertNotIn("AIzaSecretToken", enc)
            self.assertEqual(decrypt_secret(enc), "AIzaSecretToken1234")

            res = self.client.put("/api/settings", json={"gemini_api_key": "AIzaSecretToken1234"})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["gemini_api_key"], "••••1234")

            conn = app_db.get_db_connection(self._db_path)
            raw_col = conn.execute("SELECT gemini_api_key FROM settings WHERE id = 1;").fetchone()[0]
            conn.close()
            self.assertTrue(raw_col.startswith(ENC_PREFIX))

    def test_local_auth_bootstrap_login_rbac_and_audit(self):
        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            # Unauthenticated fails closed
            self.assertEqual(self.client.get("/api/rfps").status_code, 401)
            status_res = self.client.get("/api/auth/status").json()
            self.assertTrue(status_res["needs_bootstrap"])
            self.assertFalse(status_res["authenticated"])

            # Bootstrap first admin
            b = self.client.post("/api/auth/bootstrap", json={
                "email": "admin@example.com",
                "full_name": "Admin User",
                "password": "StrongPassword123!",
            })
            self.assertEqual(b.status_code, 201)
            # Second bootstrap rejected
            self.assertEqual(self.client.post("/api/auth/bootstrap", json={
                "email": "evil@example.com",
                "password": "StrongPassword123!",
            }).status_code, 409)

            # Create a viewer user
            u = self.client.post("/api/auth/users", json={
                "email": "viewer@example.com",
                "full_name": "Viewer User",
                "role": "viewer",
                "password": "ViewerPassword123!",
            })
            self.assertEqual(u.status_code, 201)
            viewer_id = u.json()["id"]

            # Cannot delete last admin
            admin_id = self.client.get("/api/auth/status").json()["user"]["id"]
            self.assertEqual(self.client.delete(f"/api/auth/users/{admin_id}").status_code, 400)

            # Audit log recorded events
            logs = self.client.get("/api/auth/audit-log").json()
            actions = [e["action"] for e in logs]
            self.assertIn("auth.bootstrap", actions)
            self.assertIn("auth.user_create", actions)

            # Sign out and sign in as viewer -> RBAC blocks admin mutations
            self.client.post("/api/auth/logout")
            self.assertEqual(self.client.get("/api/rfps").status_code, 401)
            self.assertEqual(self.client.post("/api/auth/login", json={
                "email": "viewer@example.com",
                "password": "wrong",
            }).status_code, 401)
            ok = self.client.post("/api/auth/login", json={
                "email": "viewer@example.com",
                "password": "ViewerPassword123!",
            })
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(self.client.get("/api/rfps").status_code, 200)
            self.assertEqual(self.client.put("/api/settings", json={"agency_name": "Hack"}).status_code, 403)
            self.assertEqual(self.client.delete(f"/api/auth/users/{viewer_id}").status_code, 403)

    def test_oidc_rs256_jwt_verification(self):
        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = _pub_to_jwk(priv.public_key(), kid="k1")
        now = time.time()
        with patch.dict(os.environ, {"AUTH0_DOMAIN": "demo.eu.auth0.com", "AUTH0_AUDIENCE": "https://api.demo.local"}):
            valid_tok = _sign_rs256(
                priv,
                {"alg": "RS256", "kid": "k1", "typ": "JWT"},
                {"iss": "https://demo.eu.auth0.com/", "aud": "https://api.demo.local", "sub": "auth0|123", "exp": now + 300, "role": "admin"},
            )
            claims = verify_oidc_jwt(valid_tok, "auth0", jwks_override=[jwk])
            self.assertEqual(claims["sub"], "auth0|123")

            expired_tok = _sign_rs256(
                priv,
                {"alg": "RS256", "kid": "k1"},
                {"iss": "https://demo.eu.auth0.com/", "aud": "https://api.demo.local", "sub": "auth0|123", "exp": now - 60},
            )
            with self.assertRaises(Exception):
                verify_oidc_jwt(expired_tok, "auth0", jwks_override=[jwk])

            wrong_aud_tok = _sign_rs256(
                priv,
                {"alg": "RS256", "kid": "k1"},
                {"iss": "https://demo.eu.auth0.com/", "aud": "https://other.api", "sub": "auth0|123", "exp": now + 300},
            )
            with self.assertRaises(Exception):
                verify_oidc_jwt(wrong_aud_tok, "auth0", jwks_override=[jwk])

    def test_provider_models_endpoint(self):
        mock_res = self.client.post("/api/settings/models", json={"provider": "mock"})
        self.assertEqual(mock_res.status_code, 200)
        self.assertEqual(mock_res.json()["models"][0]["id"], "mock-deterministic")

        missing = self.client.post("/api/settings/models", json={"provider": "groq"})
        self.assertEqual(missing.status_code, 200)
        self.assertEqual(missing.json()["source"], "missing_key")
        self.assertEqual(missing.json()["models"], [])

    def test_security_hardening_ssrf_traversal_headers_and_viewer_rbac(self):
        from app.services.llm import validate_outbound_url
        from app.services.hubspot import fetch_hubspot_deal, get_hubspot_config

        # 1. SSRF protections
        for bad_url in (
            "file:///etc/passwd",
            "ftp://example.com/v1",
            "http://169.254.169.254/latest/meta-data/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://0.0.0.0:11434/v1",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad_url}"):
                validate_outbound_url(bad_url)

        # Stored local_api_key must NOT be forwarded when overriding base_url
        self.client.put("/api/settings", json={
            "local_base_url": "http://127.0.0.1:11434/v1",
            "local_api_key": "local-secret-bearer-token",
        })
        ssrf_res = self.client.post("/api/settings/models", json={
            "provider": "local",
            "base_url": "http://169.254.169.254/latest/meta-data",
        })
        self.assertEqual(ssrf_res.status_code, 200)
        self.assertEqual(ssrf_res.json()["source"], "error")
        self.assertIn("Unsafe local base URL", ssrf_res.json()["error"])

        # 2. Path traversal blocked on google_credentials_path
        rfp = self.client.post("/api/rfps", json={"client_name": "Sec Audit Test"}).json()
        self.client.put("/api/settings", json={"mock_google_export": False, "google_credentials_path": "/etc/passwd"})
        exp_abs = self.client.post(f"/api/rfps/{rfp['id']}/export")
        self.assertEqual(exp_abs.status_code, 400)
        self.assertIn("application directory", exp_abs.json()["detail"])

        self.client.put("/api/settings", json={"google_credentials_path": "../../../../etc/passwd"})
        exp_rel = self.client.post(f"/api/rfps/{rfp['id']}/export")
        self.assertEqual(exp_rel.status_code, 400)
        self.assertIn("application directory", exp_rel.json()["detail"])

        # 3. HubSpot deal ID path injection + encrypted key decryption
        key = Fernet.generate_key().decode("utf-8")
        with patch.dict(os.environ, {"ENCRYPTION_KEY": key}):
            self.client.put("/api/settings", json={"hubspot_api_key": "pat-eu1-secret-hs-1234"})
            conn = app_db.get_db_connection(self._db_path)
            hs_cfg = get_hubspot_config(conn)
            self.assertEqual(hs_cfg["api_key"], "pat-eu1-secret-hs-1234")
            conn.execute("UPDATE rfps SET hubspot_deal_id = '../../contacts/1' WHERE id = ?;", (rfp["id"],))
            conn.commit()
            res_hs = fetch_hubspot_deal(conn, "../../contacts/1")
            conn.close()
            self.assertFalse(res_hs["ok"])
            self.assertTrue(res_hs["read_only"])
            self.assertIn("Invalid hubspot_deal_id", res_hs["reason"])

        # 4. Security headers present
        hdrs = self.client.get("/api/health").headers
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        self.assertEqual(hdrs.get("referrer-policy"), "strict-origin-when-cross-origin")

        # 5. Viewer write RBAC & CSRF Origin check under AUTH_MODE=local
        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            self.client.post("/api/auth/bootstrap", json={"email": "a@ex.com", "password": "StrongPassword123!"})
            self.client.post("/api/auth/users", json={"email": "v@ex.com", "role": "viewer", "password": "ViewerPassword123!"})
            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/login", json={"email": "v@ex.com", "password": "ViewerPassword123!"})
            self.assertEqual(self.client.post("/api/rfps", json={"client_name": "Blocked"}).status_code, 403)
            self.assertEqual(self.client.post("/api/services", json={"name": "Blocked"}).status_code, 403)
            self.assertEqual(self.client.post("/api/settings/models", json={"provider": "mock"}).status_code, 403)
            csrf = self.client.post(
                "/api/auth/logout",
                headers={"Origin": "https://evil.example"},
            )
            self.assertEqual(csrf.status_code, 403)

    def test_case_by_case_pricing_discounts_vat_and_docx_export(self):
        import io
        import zipfile
        # Create RFP linked to service #1 (Web Development — Headless CMS)
        rfp = self.client.post("/api/rfps", json={
            "client_name": "Harbour Charity Trust",
            "budget_notes": "SECRET CEILING £20k DO NOT EXPORT",
            "service_ids": [1],
        }).json()
        rid = rfp["id"]

        # Master rate item #1 stays untouched at £850 (explicit sync — GET is strictly read-only)
        pricing = self.client.post(f"/api/rfps/{rid}/pricing/sync-master").json()
        self.assertGreaterEqual(len(pricing["lines"]), 1)
        first = next(ln for ln in pricing["lines"] if ln["description"] == "Senior Full-Stack Engineer")
        self.assertEqual(first["master_amount"], 850.0)

        # Override rate for this charity bid: £850 -> £725, qty 10 days
        upd = self.client.put(
            f"/api/rfps/{rid}/pricing/lines/{first['id']}",
            json={
                "override_amount": 725.0,
                "quantity": 10,
                "discount_reason": "Registered charity / NFP",
                "internal_note": "INTERNAL MARGIN OK",
            },
        ).json()
        first_after = next(ln for ln in upd["lines"] if ln["id"] == first["id"])
        self.assertEqual(first_after["effective_unit"], 725.0)
        self.assertEqual(first_after["delta_vs_master"], -125.0)
        self.assertEqual(first_after["line_net"], 7250.0)

        # Apply 10% whole-bid repeat-client / charity discount + 20% UK VAT
        s_upd = self.client.put(
            f"/api/rfps/{rid}/pricing/settings",
            json={
                "discount_type": "percent",
                "discount_value": 10,
                "discount_reason": "Registered charity / NFP",
                "discount_internal_note": "SECRET DISCOUNT JUSTIFICATION",
                "vat_mode": "uk_20",
            },
        ).json()
        self.assertGreater(s_upd["totals"]["effective_discount_pct"], 0)
        self.assertEqual(s_upd["totals"]["vat_amount"], round(s_upd["totals"]["net_ex_vat"] * 0.20, 2))
        self.assertEqual(s_upd["totals"]["total_inc_vat"], round(s_upd["totals"]["net_ex_vat"] * 1.20, 2))

        # Apply deterministic table into Pricing section — verify ZERO internal note leakage
        applied = self.client.post(f"/api/rfps/{rid}/pricing/apply-to-section").json()
        self.assertIn("£725.00", applied["markdown"])
        self.assertIn("UK VAT (20%)", applied["markdown"])
        self.assertNotIn("INTERNAL MARGIN OK", applied["markdown"])
        self.assertNotIn("SECRET DISCOUNT JUSTIFICATION", applied["markdown"])

        # Master rate card is completely unchanged!
        master_items = self.client.get("/api/pricing").json()
        master_eng = next(m for m in master_items if m["description"] == "Senior Full-Stack Engineer")
        self.assertEqual(float(master_eng["amount"]), 850.0)

        # Branded .docx export contains pricing table and ZERO internal secrets
        self.client.put("/api/settings", json={"agency_name": "Meridian Systems"})
        docx_res = self.client.get(f"/api/rfps/{rid}/export/docx")
        self.assertEqual(docx_res.status_code, 200)
        self.assertIn("wordprocessingml.document", docx_res.headers["content-type"])
        with zipfile.ZipFile(io.BytesIO(docx_res.content)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8")
        self.assertIn("Harbour Charity Trust", xml)
        self.assertIn("£725.00", xml)
        self.assertNotIn("SECRET CEILING", xml)
        self.assertNotIn("SECRET DISCOUNT JUSTIFICATION", xml)
        self.assertNotIn("INTERNAL MARGIN OK", xml)

    def test_viewer_review_comments_approval_and_brand_lead_rbac(self):
        rfp = self.client.post("/api/rfps", json={"client_name": "Approval Test Client"}).json()
        rid = rfp["id"]
        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            self.client.post("/api/auth/bootstrap", json={"email": "admin@ex.com", "password": "StrongPassword123!"})
            self.client.post("/api/auth/users", json={"email": "brand@ex.com", "role": "brand_lead", "password": "BrandPassword123!"})
            self.client.post("/api/auth/users", json={"email": "editor@ex.com", "role": "editor", "password": "EditorPassword123!"})
            self.client.post("/api/auth/users", json={"email": "rev@ex.com", "role": "viewer", "password": "ViewerPassword123!"})

            # Viewer (read-only reviewer) CAN comment, resolve comment, and approve — CANNOT mutate RFP or rate card
            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/login", json={"email": "rev@ex.com", "password": "ViewerPassword123!"})
            c_res = self.client.post(f"/api/rfps/{rid}/comments", json={"body": "Clarify SLA response window."})
            self.assertEqual(c_res.status_code, 201)
            cid = c_res.json()["id"]
            self.assertEqual(self.client.patch(f"/api/rfps/{rid}/comments/{cid}", json={"status": "resolved"}).status_code, 200)
            seen = self.client.get(f"/api/rfps/{rid}").json()["content_version"]
            app_res = self.client.post(f"/api/rfps/{rid}/approval", json={"approval_status": "approved", "approval_notes": "Good to send", "content_version": seen})
            self.assertEqual(app_res.status_code, 200)
            self.assertEqual(app_res.json()["approved_by"], "rev@ex.com")
            self.assertEqual(self.client.delete(f"/api/rfps/{rid}").status_code, 403)
            self.assertEqual(self.client.post("/api/pricing", json={"description": "Bad", "unit": "fixed", "amount": 100}).status_code, 403)

            # Editor CAN submit for review and adjust bid pricing — CANNOT approve or edit master rate card
            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/login", json={"email": "editor@ex.com", "password": "EditorPassword123!"})
            self.assertEqual(self.client.post(f"/api/rfps/{rid}/approval", json={"approval_status": "in_review"}).status_code, 200)
            self.assertEqual(self.client.post(f"/api/rfps/{rid}/approval", json={"approval_status": "approved"}).status_code, 403)
            self.assertEqual(self.client.post("/api/pricing", json={"description": "Hack Master", "unit": "fixed", "amount": 1}).status_code, 403)
            self.assertEqual(self.client.post("/api/services", json={"name": "Hack Svc"}).status_code, 403)

            # Brand lead CAN edit branding & master rate card — CANNOT touch API keys
            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/login", json={"email": "brand@ex.com", "password": "BrandPassword123!"})
            self.assertEqual(self.client.put("/api/settings", json={"agency_name": "Brand Updated Co"}).status_code, 200)
            self.assertEqual(self.client.put("/api/settings", json={"claude_api_key": "sk-blocked"}).status_code, 403)
            self.assertEqual(self.client.post("/api/services", json={"name": "Brand Strategy"}).status_code, 201)

    def test_editor_margin_redaction_covers_apply_to_section_and_margin_floor(self):
        rfp = self.client.post("/api/rfps", json={"client_name": "Margin Redaction Client", "service_ids": [1]}).json()
        rid = rfp["id"]
        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            self.client.post("/api/auth/bootstrap", json={"email": "admin3@ex.com", "password": "StrongPassword123!"})
            self.client.post("/api/auth/users", json={"email": "editor3@ex.com", "role": "editor", "password": "EditorPassword123!"})

            # Admin costs every line at a 10% margin, which is below the 25% floor.
            lines = self.client.post(f"/api/rfps/{rid}/pricing/sync-master").json()["lines"]
            self.assertTrue(lines)
            for ln in lines:
                self.client.put(
                    f"/api/rfps/{rid}/pricing/lines/{ln['id']}",
                    json={"override_amount": 1000.0, "cost_rate": 900.0, "quantity": 1},
                )
            admin_totals = self.client.post(f"/api/rfps/{rid}/pricing/apply-to-section").json()["totals"]
            self.assertIsNotNone(admin_totals["total_cost"])
            self.assertIsNotNone(admin_totals["gross_margin_pct"])
            self.assertTrue(admin_totals["below_margin_floor"])
            self.assertEqual(self.client.put("/api/settings", json={"editors_see_margin": False}).status_code, 200)

            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/login", json={"email": "editor3@ex.com", "password": "EditorPassword123!"})
            responses = {
                "apply-to-section": self.client.post(f"/api/rfps/{rid}/pricing/apply-to-section"),
                "get-pricing": self.client.get(f"/api/rfps/{rid}/pricing"),
            }
            for name, res in responses.items():
                with self.subTest(endpoint=name):
                    self.assertEqual(res.status_code, 200)
                    totals = res.json()["totals"]
                    self.assertIsNone(totals["total_cost"])
                    self.assertIsNone(totals["gross_margin_gbp"])
                    self.assertIsNone(totals["gross_margin_pct"])
                    self.assertFalse(totals["below_margin_floor"])
                    self.assertFalse(totals["has_cost_data"])
                    self.assertIsNone(totals["margin_complete"])
                    self.assertIsNone(totals["costed_lines_count"])
                    # Client-facing figures are still returned.
                    self.assertGreater(totals["net_ex_vat"], 0)

            # The export gate still sees the real margin-floor breach server-side.
            readiness = self.client.get(f"/api/rfps/{rid}/export/readiness").json()
            self.assertTrue(readiness["needs_discount_approval"])

    def test_redacted_editor_cannot_read_or_wipe_internal_pricing_notes(self):
        rfp = self.client.post("/api/rfps", json={"client_name": "Internal Note Client", "service_ids": [1]}).json()
        rid = rfp["id"]
        admin_note = "MD agreed 12% to retain the account (22% margin)."
        line_note = "Supplier cost confirmed at 400/day."
        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            self.client.post("/api/auth/bootstrap", json={"email": "admin4@ex.com", "password": "StrongPassword123!"})
            self.client.post("/api/auth/users", json={"email": "editor4@ex.com", "role": "editor", "password": "EditorPassword123!"})
            line_id = self.client.post(f"/api/rfps/{rid}/pricing/sync-master").json()["lines"][0]["id"]
            self.client.put(f"/api/rfps/{rid}/pricing/settings", json={"discount_internal_note": admin_note})
            self.client.put(f"/api/rfps/{rid}/pricing/lines/{line_id}", json={"internal_note": line_note})
            self.assertEqual(self.client.put("/api/settings", json={"editors_see_margin": False}).status_code, 200)

            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/login", json={"email": "editor4@ex.com", "password": "EditorPassword123!"})
            # The raw-row metadata update must not hand back the hidden note.
            upd = self.client.put(f"/api/rfps/{rid}", json={})
            self.assertEqual(upd.status_code, 200)
            self.assertEqual(upd.json()["discount_internal_note"], "")
            pricing = self.client.get(f"/api/rfps/{rid}/pricing").json()
            self.assertTrue(pricing["margin_redacted"])
            self.assertEqual(pricing["discount_internal_note"], "")
            # Saving with the blank (redacted) notes must keep the stored ones; other edits still apply.
            res = self.client.put(
                f"/api/rfps/{rid}/pricing/settings",
                json={"discount_type": "percent", "discount_value": 5, "discount_internal_note": ""},
            )
            self.assertEqual(res.status_code, 200)
            res = self.client.put(f"/api/rfps/{rid}/pricing/lines/{line_id}", json={"internal_note": "", "quantity": 2})
            self.assertEqual(res.status_code, 200)

            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/login", json={"email": "admin4@ex.com", "password": "StrongPassword123!"})
            pricing = self.client.get(f"/api/rfps/{rid}/pricing").json()
            self.assertFalse(pricing["margin_redacted"])
            self.assertEqual(pricing["discount_internal_note"], admin_note)
            self.assertEqual(pricing["discount_value"], 5.0)
            line = next(ln for ln in pricing["lines"] if ln["id"] == line_id)
            self.assertEqual(line["internal_note"], line_note)
            self.assertEqual(line["quantity"], 2.0)
            self.assertEqual(self.client.put(f"/api/rfps/{rid}", json={}).json()["discount_internal_note"], admin_note)

    def test_nda_locked_bid_lessons_never_reach_cloud_prompts(self):
        locked = self.client.post("/api/rfps", json={"client_name": "Hush Client Ltd", "service_ids": [1]}).json()
        self.client.put(f"/api/rfps/{locked['id']}", json={
            "status": "lost",
            "local_only": True,
            "learning_note": "NDA LESSON: lead with the migration runbook.",
        })
        open_rfp = self.client.post("/api/rfps", json={"client_name": "Open Client", "service_ids": [1]}).json()
        oid = open_rfp["id"]
        sec = self.client.post(f"/api/rfps/{oid}/sections", json={
            "heading": "Delivery approach",
            "original_text": "Describe your delivery approach.",
        }).json()

        prompts = []

        def fake_call(**kwargs):
            prompts.append(kwargs["prompt"])
            return "Drafted approach.", {"engine": "claude", "model": "claude-test"}

        # Offline engine: the locked bid's lesson may be used, and does reach the prompt.
        local_lessons = self.client.get(f"/api/rfps/{oid}/learnings").json()["learnings"]
        self.assertIn("Hush Client Ltd", [ln["client_name"] for ln in local_lessons])
        with patch("app.api.rfps.call_model_with_meta", side_effect=fake_call):
            self.assertEqual(self.client.post(f"/api/rfps/{oid}/sections/{sec['id']}/generate").status_code, 200)
        self.assertIn("NDA LESSON", prompts[-1])

        # Cloud engine: lessons from NDA-locked bids are left out of the panel and the prompt.
        with patch("app.services.llm.resolve_engine", return_value=("claude", "claude-test", "sk-test")), \
             patch("app.api.rfps.call_model_with_meta", side_effect=fake_call):
            cloud_lessons = self.client.get(f"/api/rfps/{oid}/learnings").json()["learnings"]
            self.assertNotIn("Hush Client Ltd", [ln["client_name"] for ln in cloud_lessons])
            self.assertEqual(self.client.post(f"/api/rfps/{oid}/sections/{sec['id']}/generate").status_code, 200)
        self.assertNotIn("Hush Client Ltd", prompts[-1])
        self.assertNotIn("NDA LESSON", prompts[-1])

    def test_client_visible_section_edits_after_approval_reset_approval(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Approval Reset Client"}).json()["id"]
        sec = self.client.post(f"/api/rfps/{rid}/sections", json={
            "heading": "Executive summary",
            "original_text": "Summarise your proposal.",
        }).json()

        def approve():
            seen = self.client.get(f"/api/rfps/{rid}").json()["content_version"]
            res = self.client.post(f"/api/rfps/{rid}/approval", json={"approval_status": "approved", "content_version": seen})
            self.assertEqual(res.status_code, 200)

        def approval_status():
            return self.client.get(f"/api/rfps/{rid}").json()["approval_status"]

        for field, value in (("heading", "Executive summary – revised"), ("sort_order", 99)):
            with self.subTest(field=field):
                approve()
                self.client.put(f"/api/rfps/{rid}/sections/{sec['id']}", json={field: value})
                self.assertEqual(approval_status(), "in_review")

        # Re-sending unchanged values, or editing internal-only fields, keeps the approval.
        approve()
        current = self.client.get(f"/api/rfps/{rid}").json()["sections"][0]
        self.client.put(f"/api/rfps/{rid}/sections/{sec['id']}", json={"heading": current["heading"], "classification": "gap"})
        self.assertEqual(approval_status(), "approved")

    def test_bootstrap_requires_setup_token_in_production(self):
        creds = {"email": "first@ex.com", "password": "StrongPassword123!"}
        with patch.dict(os.environ, {"AUTH_MODE": "local", "APP_ENV": "production"}):
            os.environ.pop("BOOTSTRAP_TOKEN", None)
            status_res = self.client.get("/api/auth/status").json()
            self.assertTrue(status_res["needs_bootstrap"])
            self.assertTrue(status_res["bootstrap_token_required"])
            # No token configured: production refuses to hand the instance to the first caller.
            self.assertEqual(self.client.post("/api/auth/bootstrap", json=creds).status_code, 403)

            os.environ["BOOTSTRAP_TOKEN"] = "short"
            self.assertEqual(self.client.post("/api/auth/bootstrap", json={**creds, "bootstrap_token": "short"}).status_code, 403)

            os.environ["BOOTSTRAP_TOKEN"] = "setup-token-0123456789abcdef"
            self.assertEqual(self.client.post("/api/auth/bootstrap", json=creds).status_code, 403)
            self.assertEqual(self.client.post("/api/auth/bootstrap", json={**creds, "bootstrap_token": "wrong-token-0123456789"}).status_code, 403)
            ok = self.client.post("/api/auth/bootstrap", json={**creds, "bootstrap_token": "setup-token-0123456789abcdef"})
            self.assertEqual(ok.status_code, 201)
            self.assertEqual(ok.json()["user"]["role"], "admin")
            again = self.client.post("/api/auth/bootstrap", json={**creds, "bootstrap_token": "setup-token-0123456789abcdef"})
            self.assertEqual(again.status_code, 409)
            self.assertFalse(self.client.get("/api/auth/status").json()["bootstrap_token_required"])

    def test_clerk_org_roles_only_count_for_the_pinned_org(self):
        from app.services.auth import _map_role_from_claims

        def principal_for(claims, org_pin=None):
            env = {"AUTH_MODE": "clerk", "CLERK_ISSUER": "https://clerk.example.test"}
            with patch.dict(os.environ, env), patch("app.services.auth.verify_oidc_jwt", return_value=claims):
                os.environ.pop("CLERK_ORG_ID", None)
                if org_pin:
                    os.environ["CLERK_ORG_ID"] = org_pin
                return self.client.get("/api/auth/status", headers={"Authorization": "Bearer test-token"}).json()

        self_made_org = {"sub": "user_1", "email": "a@ex.com", "org_id": "org_attacker", "org_role": "org:admin"}
        # Without a pinned org, a self-created organisation's admin role is ignored, leaving no role at all.
        self.assertFalse(principal_for(self_made_org)["authenticated"])
        with patch.dict(os.environ, {}):
            os.environ.pop("CLERK_ORG_ID", None)
            self.assertEqual(_map_role_from_claims({"role": "org:admin"}), None)
            self.assertEqual(_map_role_from_claims({"groups": ["org:admin"]}), None)
            self.assertEqual(_map_role_from_claims({"role": "admin"}), "admin")
        # With the org pinned, members of other organisations are refused outright...
        self.assertFalse(principal_for(self_made_org, org_pin="org_agency")["authenticated"])
        self.assertFalse(principal_for({"sub": "user_2", "email": "b@ex.com"}, org_pin="org_agency")["authenticated"])
        # ...and the agency's own org roles are honoured (v1 and v2 session tokens).
        member = {"sub": "user_3", "email": "c@ex.com", "org_id": "org_agency", "org_role": "org:admin"}
        self.assertEqual(principal_for(member, org_pin="org_agency")["user"]["role"], "admin")
        for rol, expected in (("admin", "admin"), ("member", "editor")):
            v2 = {"sub": "user_4", "email": "d@ex.com", "o": {"id": "org_agency", "rol": rol}}
            self.assertEqual(principal_for(v2, org_pin="org_agency")["user"]["role"], expected)
        v2_other_org = {"sub": "user_5", "email": "e@ex.com", "o": {"id": "org_attacker", "rol": "admin"}}
        self.assertFalse(principal_for(v2_other_org)["authenticated"])
        self.assertFalse(principal_for(v2_other_org, org_pin="org_agency")["authenticated"])

    def _sign_in_users(self, *roles):
        """Create an admin plus one user per role; return {role: bearer headers}."""
        creds = {"email": "root@ex.com", "password": "StrongPassword123!"}
        self.assertEqual(self.client.post("/api/auth/bootstrap", json=creds).status_code, 201)
        out = {"admin": {"Authorization": f"Bearer {self.client.cookies['rfp_session']}"}}
        for role in roles:
            self.client.cookies.clear()  # a session cookie would win over the bearer header
            user = {"email": f"{role}@ex.com", "password": "StrongPassword123!"}
            self.client.post("/api/auth/users", json={**user, "role": role}, headers=out["admin"])
            self.client.post("/api/auth/login", json=user)
            out[role] = {"Authorization": f"Bearer {self.client.cookies['rfp_session']}"}
        self.client.cookies.clear()
        return out

    def test_viewer_cannot_write_by_forging_the_host_header(self):
        from types import SimpleNamespace
        from fastapi import HTTPException
        from app.main import _require_write_for_editors
        from app.services.auth import Principal

        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            auth = self._sign_in_users("viewer")
            rid = self.client.post("/api/rfps", json={"client_name": "Original"}, headers=auth["admin"]).json()["id"]
            forged = {**auth["viewer"], "Host": "x/api/rfps/1/comments?"}
            self.assertEqual(self.client.put(f"/api/rfps/{rid}", json={"client_name": "Changed"}, headers=forged).status_code, 403)
            comment = self.client.post(f"/api/rfps/{rid}/comments", json={"body": "Looks good"}, headers=auth["viewer"])
            self.assertEqual(comment.status_code, 201)

        # The check itself must use the routed path, whatever the framework makes of request.url.
        viewer = Principal(user_id=1, email="v@ex.com", full_name="V", role="viewer", provider="local")
        request = SimpleNamespace(method="PUT", scope={"path": "/api/rfps/1"}, url=SimpleNamespace(path="/api/rfps/1/comments"))
        with self.assertRaises(HTTPException):
            _require_write_for_editors(request, viewer)

    def test_sso_accounts_without_a_role_are_refused(self):
        def call(mode, claims, **env):
            with patch.dict(os.environ, {"AUTH_MODE": mode, **env}), patch("app.services.auth.verify_oidc_jwt", return_value=claims):
                for name in {"CLERK_ORG_ID", "SSO_DEFAULT_ROLE"} - set(env):
                    os.environ.pop(name, None)
                return self.client.get("/api/rfps", headers={"Authorization": "Bearer test-token"}).status_code

        stranger = {"sub": "s1", "email": "stranger@elsewhere.test"}
        for mode in ("auth0", "okta", "clerk"):
            with self.subTest(mode=mode):
                self.assertEqual(call(mode, stranger), 403)
                self.assertEqual(call(mode, {**stranger, "role": "authenticated"}), 403)
                self.assertEqual(call(mode, {**stranger, "role": "viewer"}), 200)
                self.assertEqual(call(mode, {**stranger, "groups": ["rfp-editor"]}), 200)
                self.assertEqual(call(mode, stranger, SSO_DEFAULT_ROLE="viewer"), 200)
                self.assertEqual(call(mode, stranger, SSO_DEFAULT_ROLE="admin"), 403)
        # Membership of the pinned Clerk organisation is itself permission to view.
        self.assertEqual(call("clerk", {**stranger, "org_id": "org_agency"}, CLERK_ORG_ID="org_agency"), 200)

    def test_simultaneous_logins_cannot_exceed_the_attempt_limit(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            self._sign_in_users("editor")
            good = {"email": "editor@ex.com", "password": "StrongPassword123!"}
            # Correct passwords never use up the allowance.
            for _ in range(12):
                self.assertEqual(self.client.post("/api/auth/login", json=good).status_code, 200)

            n = 30
            barrier = threading.Barrier(n)

            def guess(_):
                client = TestClient(app)
                barrier.wait()
                return client.post("/api/auth/login", json={**good, "password": "wrong"}).status_code

            with ThreadPoolExecutor(n) as pool:
                codes = list(pool.map(guess, range(n)))
            self.assertEqual((codes.count(401), codes.count(429)), (8, n - 8))

    def test_other_websites_cannot_use_an_app_without_login(self):
        planted = '{"client_name": "Planted by a website"}'

        def upload(**headers):
            return self.client.post("/api/rfps/upload", content=planted, headers={"Content-Type": "text/plain", **headers}).status_code

        with patch.dict(os.environ, {"AUTH_MODE": "disabled"}):
            os.environ.pop("ALLOWED_HOSTS", None)
            for origin in ("https://evil.example", "null", "http://localhost.evil.example"):
                with self.subTest(origin=origin):
                    self.assertEqual(upload(Origin=origin), 403)
            for origin in ("http://localhost:3010", "http://localhost:5999", "http://testserver"):
                with self.subTest(origin=origin):
                    self.assertEqual(upload(Origin=origin), 201)
            self.assertEqual(upload(), 201)  # scripts and curl send no Origin

            for host, expected in (
                ("evil.example", 403), ("evil.example:4010", 403), ("x/api/health?", 403),
                ("localhost:4010", 200), ("127.0.0.1:4010", 200), ("[::1]:4010", 200), ("backend:4010", 200),
            ):
                with self.subTest(host=host):
                    self.assertEqual(self.client.get("/api/rfps", headers={"Host": host}).status_code, expected)
            with patch.dict(os.environ, {"ALLOWED_HOSTS": "bids.example.test"}):
                self.assertEqual(self.client.get("/api/rfps", headers={"Host": "bids.example.test"}).status_code, 200)

    def test_viewers_cannot_look_up_crm_deals(self):
        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            auth = self._sign_in_users("viewer", "editor")
            url = "/api/crm/deals/hubspot/12345?dry_run=true"
            self.assertEqual(self.client.get(url, headers=auth["viewer"]).status_code, 403)
            self.assertEqual(self.client.get(url, headers=auth["editor"]).status_code, 200)

    def test_local_launchers_stay_on_this_machine(self):
        root = Path(__file__).resolve().parents[2]
        for name in ("start.sh", "frontend/vite.config.js"):
            with self.subTest(file=name):
                self.assertNotIn("0.0.0.0", (root / name).read_text())
        for line in (root / "docker-compose.yml").read_text().splitlines():
            if re.match(r'\s*- "[\d.:]*\d+:\d+"', line):
                self.assertIn('"127.0.0.1:', line)

    def test_tests_never_use_the_real_database(self):
        from app.services.llm import resolve_engine

        real = Path(__file__).resolve().parents[1] / "data" / "rfp_assistant.db"
        self.assertNotEqual(Path(self._orig_db).resolve(), real)
        app_db.DATABASE_PATH = self._orig_db
        self.assertEqual(resolve_engine("classification")[0], "mock")

    def test_settings_save_response_hides_secrets_from_brand_lead(self):
        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            for name in ("CLAUDE_API_KEY", "ANTHROPIC_API_KEY"):
                os.environ.pop(name, None)
            self.client.post("/api/auth/bootstrap", json={"email": "admin5@ex.com", "password": "StrongPassword123!"})
            self.client.post("/api/auth/users", json={"email": "brand5@ex.com", "role": "brand_lead", "password": "BrandPassword123!"})
            self.assertEqual(self.client.put("/api/settings", json={"claude_api_key": "sk-ant-test-abcdef123456"}).status_code, 200)

            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/login", json={"email": "brand5@ex.com", "password": "BrandPassword123!"})
            for body in ({"agency_name": "Brand Five Co"}, {}):
                with self.subTest(body=body):
                    res = self.client.put("/api/settings", json=body)
                    self.assertEqual(res.status_code, 200)
                    data = res.json()
                    self.assertEqual(data["claude_api_key"], "")
                    self.assertEqual(data["google_credentials_path"], "")
                    self.assertEqual(data["hubspot_portal_id"], "")

    def test_kb_copy_of_nda_locked_bid_stays_out_of_prompts(self):
        import sqlite3 as _sqlite3
        from app.services.learning import get_won_tov_exemplars
        from app.services.vector_store import get_vector_store

        rfp = self.client.post("/api/rfps", json={"client_name": "Quiet Partner Ltd", "service_ids": [1]}).json()
        rid = rfp["id"]
        sec = self.client.post(f"/api/rfps/{rid}/sections", json={"heading": "Approach", "original_text": "Describe your approach."}).json()
        self.client.put(f"/api/rfps/{rid}/sections/{sec['id']}", json={"final_content": "Our QUIETPARTNER delivery approach."})
        self.client.put(f"/api/rfps/{rid}", json={"status": "won"})
        doc_id = self.client.post(f"/api/rfps/{rid}/archive-to-kb").json()["kb_document_id"]

        def tov_ids():
            conn = _sqlite3.connect(self._db_path)
            conn.row_factory = _sqlite3.Row
            try:
                return {ex["kb_document_id"] for ex in get_won_tov_exemplars(conn, service_ids=[1], limit=100)}
            finally:
                conn.close()

        def indexed():
            return doc_id in get_vector_store().fallback.documents

        self.assertIn(doc_id, tov_ids())
        self.assertTrue(indexed())

        # Locking the bid pulls its KB copy out of RAG and tone-of-voice prompts.
        self.client.put(f"/api/rfps/{rid}", json={"local_only": True})
        self.assertNotIn(doc_id, tov_ids())
        self.assertFalse(indexed())
        # Editing the KB copy while locked must not slip it back into the index.
        self.assertEqual(self.client.put(f"/api/kb/{doc_id}", json={"title": "Renamed while locked"}).status_code, 200)
        self.assertFalse(indexed())

        # Unlocking restores it.
        self.client.put(f"/api/rfps/{rid}", json={"local_only": False})
        self.assertIn(doc_id, tov_ids())
        self.assertTrue(indexed())

        # Deleting the bid while locked marks its KB copy as excluded.
        self.client.put(f"/api/rfps/{rid}", json={"local_only": True})
        self.assertEqual(self.client.delete(f"/api/rfps/{rid}").status_code, 200)
        self.assertNotIn(doc_id, tov_ids())
        doc = self.client.get(f"/api/kb/{doc_id}").json()
        self.assertTrue(doc["exclude_from_learning"])

    def test_kb_docx_upload_archive_and_local_only_lock(self):
        import io
        from docx import Document

        # Build an in-memory .docx for KB upload
        doc = Document()
        doc.add_heading("NHS Replatforming Case Study", level=1)
        doc.add_paragraph("Delivered 99.99% uptime and WCAG 2.2 AA compliance.")
        buf = io.BytesIO()
        doc.save(buf)

        up = self.client.post(
            "/api/kb/upload",
            data={"title": "Uploaded DOCX Case Study", "type": "case_study", "outcome": "n/a"},
            files={"file": ("case_study.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        self.assertEqual(up.status_code, 201)
        self.assertIn("Uploaded DOCX Case Study", up.json()["title"])

        # Archive won RFP -> KB
        rfp = self.client.post("/api/rfps", json={"client_name": "Winning Trust"}).json()
        self.client.put(f"/api/rfps/{rfp['id']}", json={
            "status": "won",
            "outcome_feedback": "Strong accessibility credentials.",
        })
        self.client.post(f"/api/rfps/{rfp['id']}/sections", json={"heading": "Approach", "original_text": "Describe approach."})
        arch = self.client.post(f"/api/rfps/{rfp['id']}/archive-to-kb")
        self.assertEqual(arch.status_code, 201)
        self.assertEqual(arch.json()["outcome"], "won")

        # Per-RFP local_only confidentiality lock blocks cloud LLM provider
        self.client.put("/api/settings", json={
            "classification_provider": "gemini",
            "classification_model": "gemini-flash-latest",
            "gemini_api_key": "AIzaFakeKeyForGuardTest1234",
        })
        self.client.put(f"/api/rfps/{rfp['id']}", json={"local_only": True})
        with patch.dict(os.environ, {"MOCK_LLM": "0", "TEST_MODE": "0"}):  # CI forces the mock engine
            blocked = self.client.post(f"/api/rfps/{rfp['id']}/classify")
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("local models only", blocked.json()["detail"])

    def test_pdf_export_and_brief_assessment(self):
        import io
        import zipfile
        import pdfplumber

        # Valid 1x1 PNG data URI for header & footer image embedding tests
        tiny_png = (
            "data:image/png;base64,"
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        self.client.put("/api/settings", json={
            "agency_name": "Kestrel Partners LLP",
            "doc_page_size": "a4",
            "doc_different_first_page": True,
            "doc_cover_show_legal_footer": True,
            "doc_cover_subtitle": "Tender Submission",
            "doc_header_text": "{{agency_name}} Bid",
            "doc_header_logo": tiny_png,
            "doc_header_image_position": "left",
            "doc_footer_text": "Confidential — {{client_name}}",
            "doc_footer_image": tiny_png,
            "doc_footer_image_position": "right",
            "doc_company_legal_name": "Kestrel Partners LLP",
            "doc_company_reg_number": "OC412345",
            "doc_vat_number": "VAT: GB 987 6543 21",
            "doc_registered_address": "14 Harbour Way, Bristol, BS1 5AA",
            "doc_contact_line": "bids@kestrel.example",
        })
        rfp = self.client.post("/api/rfps", json={
            "client_name": "Northsea Trust & Co",
            "budget_notes": "TOP SECRET MARGIN £99,999",
            "service_ids": [1],
        }).json()
        rid = rfp["id"]

        # Section 1: pre-numbered "1. " heading must NOT repeat as "01. 1. "
        s1 = self.client.post(f"/api/rfps/{rid}/sections", json={
            "heading": "1. Technical Delivery & Pricing",
            "original_text": "Describe accessibility testing, headless CMS architecture, and fixed pricing.",
        }).json()
        s1_text = (
            "We deliver accessible headless CMS architecture with automated WCAG 2.2 AA testing "
            "and zero downtime migrations. Security checks handle inputs like <script>&entities safely. "
            "Our team brings ten years of public-sector delivery experience and clear SLA commitments.\n\n"
            "| Item | Unit | Qty | Rate | Discount | Line Total |\n"
            "| --- | --- | --- | --- | --- | --- |\n"
            "| Discovery & Architecture | fixed | 1 | £4,500.00 | — | £4,500.00 |"
        )
        self.client.put(f"/api/rfps/{rid}/sections/{s1['id']}", json={"draft_content": s1_text, "final_content": s1_text})

        # Section 2: blank section -> blocker
        self.client.post(f"/api/rfps/{rid}/sections", json={
            "heading": "2.0 Disaster Recovery Plan",
            "original_text": "Detail RTO and RPO targets.",
        })

        # Section 3: contains unresolved [MORE INFO REQUIRED] marker -> blocker
        s3 = self.client.post(f"/api/rfps/{rid}/sections", json={
            "heading": "3.1 NHS Telemetry Credentials",
            "original_text": "Provide NHS Digital telemetry case studies.",
        }).json()
        s3_text = "We follow ISO 27001 controls. [MORE INFO REQUIRED: Provide NHS telemetry case study]"
        self.client.put(f"/api/rfps/{rid}/sections/{s3['id']}", json={"draft_content": s3_text, "final_content": s3_text})

        # 1. Branded PDF export honours template, deduplicates numbers, embeds images, leaks zero secrets
        pdf_res = self.client.get(f"/api/rfps/{rid}/export/pdf")
        self.assertEqual(pdf_res.status_code, 200)
        self.assertEqual(pdf_res.headers["content-type"], "application/pdf")
        self.assertTrue(pdf_res.content.startswith(b"%PDF-"))
        with pdfplumber.open(io.BytesIO(pdf_res.content)) as pdf:
            self.assertGreaterEqual(len(pdf.pages), 2)
            p1_txt = pdf.pages[0].extract_text() or ""
            p2_txt = pdf.pages[1].extract_text() or ""
            extracted = "\n".join(page.extract_text() or "" for page in pdf.pages)
        # Cover has subtitle & legal footer, NO running header / Page 1 of 1
        self.assertIn("Tender Submission", p1_txt)
        self.assertIn("OC412345", p1_txt)
        self.assertIn("14 Harbour Way, Bristol", p1_txt)
        self.assertNotIn("Page 1 of", p1_txt)
        self.assertNotIn("Kestrel Partners LLP Bid", p1_txt)
        # Body page has custom header, footer, Page 1 of 1, legal line
        self.assertIn("Kestrel Partners LLP Bid", p2_txt)
        self.assertIn("Confidential — Northsea Trust & Co", p2_txt)
        self.assertIn("VAT: GB 987 6543 21", p2_txt)
        self.assertIn("Page 1 of 1", p2_txt)
        # No repeated section numbers
        self.assertNotIn("01. 1.", extracted)
        self.assertNotIn("02. 2.0", extracted)
        self.assertNotIn("03. 3.1", extracted)
        self.assertIn("01. Technical Delivery & Pricing", p1_txt)
        self.assertIn("02. Disaster Recovery Plan", p1_txt)
        self.assertIn("3.1 NHS Telemetry Credentials", p1_txt)
        self.assertIn("£4,500.00", extracted)
        self.assertIn("<script>&entities", extracted)
        self.assertNotIn("TOP SECRET MARGIN", extracted)

        # 2. Word (.docx) export also honours template images, legal line, differentFirstPage & clean numbering
        docx_res = self.client.get(f"/api/rfps/{rid}/export/docx")
        self.assertEqual(docx_res.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(docx_res.content)) as zf:
            names = zf.namelist()
            doc_xml = zf.read("word/document.xml").decode("utf-8")
            hdr_xml = "".join(zf.read(n).decode("utf-8") for n in names if n.startswith("word/header"))
            ftr_xml = "".join(zf.read(n).decode("utf-8") for n in names if n.startswith("word/footer"))
            media_files = [n for n in names if n.startswith("word/media/")]
        self.assertGreaterEqual(len(media_files), 1)
        self.assertIn("drawing", hdr_xml)
        self.assertIn("drawing", ftr_xml)
        self.assertIn("Kestrel Partners LLP Bid", hdr_xml)
        self.assertIn("OC412345", ftr_xml)
        self.assertIn("NUMPAGES", ftr_xml)
        self.assertNotIn("01. 1.", doc_xml)
        self.assertNotIn("TOP SECRET MARGIN", doc_xml)

        # 3. Config bundle includes document_template without losing secrets
        bundle = self.client.get("/api/settings/bundle").json()
        self.assertEqual(bundle["document_template"]["doc_company_reg_number"], "OC412345")
        self.assertTrue(bundle["document_template"]["doc_different_first_page"])

        # 4. Assessment state initially empty & honestly flags no live AI configured
        empty = self.client.get(f"/api/rfps/{rid}/assessment")
        self.assertEqual(empty.status_code, 200)
        self.assertIsNone(empty.json()["assessment"])
        self.assertFalse(empty.json()["engine_info"]["ai_available"])

        # 5. Mock mode runs structural checks ONLY (no fake quality score!)
        run = self.client.post(f"/api/rfps/{rid}/assess")
        self.assertEqual(run.status_code, 200)
        self.assertEqual(run.headers.get("x-llm-engine"), "mock")
        report = run.json()
        self.assertEqual(report["mode"], "structural_only")
        self.assertIsNone(report["overall_score"])
        by_heading = {s["heading"]: s for s in report["sections"]}
        self.assertIsNone(by_heading["1. Technical Delivery & Pricing"]["score"])
        self.assertEqual(by_heading["1. Technical Delivery & Pricing"]["status"], "ready")
        self.assertEqual(by_heading["2.0 Disaster Recovery Plan"]["status"], "missing")
        self.assertEqual(by_heading["3.1 NHS Telemetry Credentials"]["status"], "missing")
        self.assertEqual(report["verdict"], "Blockers found")

        # 6. Snapshot persisted cleanly
        saved = self.client.get(f"/api/rfps/{rid}/assessment")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["assessment"]["mode"], "structural_only")
        self.assertIsNone(saved.json()["assessment"]["overall_score"])

        # 7. Simulated live LLM produces criterion-by-criterion AI rubric review & keeps hard caps
        fake_llm_json = json.dumps({
            "executive_verdict": "Solid technical core, but disaster recovery is blank and NHS proof is missing.",
            "top_risks": ["Missing DR RTO/RPO targets", "No verified NHS case study"],
            "win_themes": ["WCAG 2.2 AA automated testing"],
            "cross_section_issues": ["Pricing schedule omits optional migration contingency"],
            "sections": [
                {
                    "section_id": s1["id"],
                    "status": "meets",
                    "score": 88,
                    "criteria": [{
                        "requirement": "Headless CMS and WCAG 2.2 AA",
                        "status": "met",
                        "evidence": "accessible headless CMS architecture with automated WCAG 2.2 AA testing",
                        "note": "Directly addressed with clear technical control.",
                    }],
                    "fluff_warnings": [],
                    "missing_proof": [],
                    "rewrite_hint": "Name the accessibility audit tool used in CI.",
                },
                {
                    "section_id": s3["id"],
                    "status": "meets",
                    "score": 95,  # Must still be hard-capped <= 45 because of [MORE INFO REQUIRED]!
                    "criteria": [],
                    "fluff_warnings": [],
                    "missing_proof": ["NHS telemetry reference project"],
                    "rewrite_hint": "Replace marker with named Trust outcome.",
                },
            ],
        })
        with patch("app.services.assessment.resolve_engine", return_value=("gemini", "gemini-flash-latest", "k")), \
             patch("app.services.assessment.call_model_with_meta", return_value=(fake_llm_json, {"engine": "gemini", "model": "gemini-flash-latest"})):
            ai_run = self.client.post(f"/api/rfps/{rid}/assess")
        self.assertEqual(ai_run.status_code, 200)
        ai_rep = ai_run.json()
        self.assertEqual(ai_rep["mode"], "ai_rubric")
        self.assertEqual(ai_rep["top_risks"], ["Missing DR RTO/RPO targets", "No verified NHS case study"])
        ai_by_h = {s["heading"]: s for s in ai_rep["sections"]}
        self.assertEqual(ai_by_h["1. Technical Delivery & Pricing"]["score"], 88)
        self.assertEqual(ai_by_h["1. Technical Delivery & Pricing"]["criteria"][0]["status"], "met")
        self.assertEqual(ai_by_h["2.0 Disaster Recovery Plan"]["score"], 0)
        self.assertLessEqual(ai_by_h["3.1 NHS Telemetry Credentials"]["score"], 45)

        # 8. Per-RFP local_only NDA lock blocks cloud assessment
        self.client.put("/api/settings", json={
            "generation_provider": "gemini",
            "generation_model": "gemini-flash-latest",
            "gemini_api_key": "AIzaFakeKeyForAssessLock1234",
        })
        self.client.put(f"/api/rfps/{rid}", json={"local_only": True})
        with patch.dict(os.environ, {"MOCK_LLM": "0", "TEST_MODE": "0"}):  # CI forces the mock engine
            blocked = self.client.post(f"/api/rfps/{rid}/assess")
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("local models only", blocked.json()["detail"])

    def test_self_improving_learning_tov_exclusion_and_readiness(self):
        import io
        import pdfplumber
        from app.services.learning import classify_feedback_category

        # 1. Feedback noise classifier
        self.assertEqual(classify_feedback_category("Lost purely on price — competitor undercut by 20%."), "commercial_noise")
        self.assertEqual(classify_feedback_category("They stayed with the incumbent due to an existing relationship."), "relationship_noise")
        self.assertEqual(classify_feedback_category("Project paused and shelved after budget freeze."), "timing_scope")
        self.assertEqual(classify_feedback_category("Needed a clearer SLA table and stronger NHS case study."), "actionable")

        # 2. Create KB won proposal exemplars: one included, one excluded from learning
        good = self.client.post("/api/kb", json={
            "title": "Included Won Proposal",
            "type": "past_proposal",
            "outcome": "won",
            "content": "Direct UK delivery cadence with named technical leads and measurable conversion gains.",
            "service_ids": [1],
            "exclude_from_learning": False,
        }).json()
        excl = self.client.post("/api/kb", json={
            "title": "Legacy Off-Brand Won Proposal",
            "type": "past_proposal",
            "outcome": "won",
            "content": "UniqueLegacyTokenXYZ we used to write in corporate clichés.",
            "service_ids": [1],
            "exclude_from_learning": True,
        }).json()

        # Excluded doc remains visible when browsing catalogue, strictly hidden from semantic search / RAG
        cat_ids = [d["id"] for d in self.client.get("/api/kb").json()]
        self.assertIn(excl["id"], cat_ids)
        search_res = self.client.get("/api/kb?query=UniqueLegacyTokenXYZ").json()
        self.assertNotIn(excl["id"], [d["id"] for d in search_res])

        # 3. Record past outcomes: noise loss, actionable loss, excluded actionable win
        r_noise = self.client.post("/api/rfps", json={"client_name": "Cheapskate Co", "service_ids": [1]}).json()
        u_noise = self.client.put(f"/api/rfps/{r_noise['id']}", json={
            "status": "lost",
            "outcome_feedback": "They chose a cheaper agency on price alone.",
        }).json()
        self.assertEqual(u_noise["feedback_category"], "commercial_noise")

        r_lesson = self.client.post("/api/rfps", json={"client_name": "Council Bid", "service_ids": [1]}).json()
        self.client.put(f"/api/rfps/{r_lesson['id']}", json={
            "status": "lost",
            "outcome_feedback": "Missing dedicated SLA response-time table.",
            "learning_note": "Always include a clear SLA response-time table.",
        })

        r_excl = self.client.post("/api/rfps", json={"client_name": "Weird Legacy Bid", "service_ids": [1]}).json()
        self.client.put(f"/api/rfps/{r_excl['id']}", json={
            "status": "won",
            "outcome_feedback": "Won with massive discount.",
            "learning_note": "Ignore this quirky one-off win.",
            "exclude_from_learning": True,
        })

        # Target RFP receives ONLY the actionable lesson & non-excluded won TOV exemplar
        target = self.client.post("/api/rfps", json={
            "client_name": "Next NHS Trust",
            "deadline": "2027-01-22",
            "service_ids": [1],
        }).json()
        tid = target["id"]
        lrn = self.client.get(f"/api/rfps/{tid}/learnings").json()
        self.assertEqual(lrn["suppressed_noise_count"], 1)
        learn_clients = [x["client_name"] for x in lrn["learnings"]]
        self.assertIn("Council Bid", learn_clients)
        self.assertNotIn("Cheapskate Co", learn_clients)
        self.assertNotIn("Weird Legacy Bid", learn_clients)
        ex_titles = [e["title"] for e in lrn["tov_exemplars"]]
        self.assertIn("Included Won Proposal", ex_titles)
        self.assertNotIn("Legacy Off-Brand Won Proposal", ex_titles)

        # 4. Pricing out-of-sync readiness detection & clearing
        self.client.post(f"/api/rfps/{tid}/pricing/sync-master")
        self.client.post(f"/api/rfps/{tid}/sections", json={
            "heading": "Commercial Schedule",
            "original_text": "Provide rates.",
            "classification": "pricing",
            "draft_content": "Old stale £850.00 master list",
        })
        rd_before = self.client.get(f"/api/rfps/{tid}/export/readiness").json()
        self.assertTrue(rd_before["pricing_out_of_sync"])
        self.client.post(f"/api/rfps/{tid}/pricing/apply-to-section")
        rd_after = self.client.get(f"/api/rfps/{tid}/export/readiness").json()
        self.assertFalse(rd_after["pricing_out_of_sync"])

        # 5. Default PDF cover hides internal product tagline & formats deadline in UK style
        self.client.put("/api/settings", json={"product_tagline": "RFP Response Assistant", "doc_cover_show_tagline": False})
        pdf_bytes = self.client.get(f"/api/rfps/{tid}/export/pdf").content
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            p1 = pdf.pages[0].extract_text() or ""
        self.assertNotIn("RFP RESPONSE ASSISTANT", p1)
        self.assertIn("22 Jan 2027", p1)
        self.assertNotIn("2027-01-22", p1)

        # 6. brand_lead can update Brand Voice & learning toggles (still blocked from API keys)
        with patch.dict(os.environ, {"AUTH_MODE": "local"}):
            self.client.post("/api/auth/bootstrap", json={"email": "admin2@ex.com", "password": "StrongPassword123!"})
            self.client.post("/api/auth/users", json={"email": "brand2@ex.com", "role": "brand_lead", "password": "BrandPassword123!"})
            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/login", json={"email": "brand2@ex.com", "password": "BrandPassword123!"})
            ok_voice = self.client.put("/api/settings", json={
                "tone_of_voice_prompt": "Write like {{agency_name}} — clear, direct UK English.",
                "tov_banned_phrases": "leverage synergies, world-class",
                "tov_learn_from_won": True,
                "tov_uk_english": True,
                "doc_cover_show_tagline": False,
            })
            self.assertEqual(ok_voice.status_code, 200)
            self.assertEqual(self.client.put("/api/settings", json={"gemini_api_key": "blocked"}).status_code, 403)

    def test_pipeline_extras_margin_kb_metadata_watermark_and_hubspot(self):
        import io
        import pdfplumber

        # 1. Bid owner & HubSpot sync endpoint
        rfp = self.client.post("/api/rfps", json={
            "client_name": "Meridian Health",
            "bid_owner": "Sarah Jenkins",
            "value": 50000,
            "service_ids": [1],
        }).json()
        rid = rfp["id"]
        self.assertEqual(rfp["bid_owner"], "Sarah Jenkins")
        self.client.put(f"/api/rfps/{rid}", json={"hubspot_deal_id": "99887766"})
        hs = self.client.get("/api/crm/deals/hubspot/99887766").json()
        self.assertTrue(hs["ok"])
        self.assertTrue(hs["read_only"])
        self.assertEqual(hs["http_method"], "GET")
        self.assertEqual(hs["mode"], "dry_run")
        self.assertEqual(hs["deal_id"], "99887766")
        # Write endpoints must remain disabled (405)
        self.assertEqual(self.client.post(f"/api/rfps/{rid}/sync-hubspot").status_code, 405)

        # 2. Internal cost rate & gross margin (NEVER exported!)
        pr = self.client.post(f"/api/rfps/{rid}/pricing/sync-master").json()
        line = pr["lines"][0]
        upd = self.client.put(
            f"/api/rfps/{rid}/pricing/lines/{line['id']}",
            json={"override_amount": 1000.0, "cost_rate": 550.0, "quantity": 10},
        ).json()
        self.assertTrue(upd["totals"]["has_cost_data"])
        self.assertIsNotNone(upd["totals"]["gross_margin_gbp"])
        self.assertIsNotNone(upd["totals"]["gross_margin_pct"])

        applied = self.client.post(f"/api/rfps/{rid}/pricing/apply-to-section").json()
        self.assertNotIn("550.00", applied["markdown"])
        self.assertNotIn("gross margin", applied["markdown"].lower())

        # 3. PDF draft_watermark & strip_markers
        s_gap = self.client.post(f"/api/rfps/{rid}/sections", json={
            "heading": "Security Proof",
            "original_text": "Describe security proof.",
        }).json()
        self.client.put(
            f"/api/rfps/{rid}/sections/{s_gap['id']}",
            json={"draft_content": "We run ISO controls. [MORE INFO REQUIRED: Add renewal date]", "final_content": "We run ISO controls. [MORE INFO REQUIRED: Add renewal date]"},
        )
        pdf_bytes = self.client.get(f"/api/rfps/{rid}/export/pdf?draft_watermark=true&strip_markers=true").content
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            body_txt = pdf.pages[1].extract_text() or ""
            chars = "".join(c["text"] for c in pdf.pages[1].chars if c.get("size", 0) > 50)
        self.assertIn("DRAFT", chars)
        self.assertNotIn("MORE INFO REQUIRED", body_txt)
        self.assertNotIn("550.00", body_txt)

        # 4. Structured KB metadata (NDA flag, sector, metrics, accreditation expiry)
        kb = self.client.post("/api/kb", json={
            "title": "Anonymous FinTech Migration",
            "type": "case_study",
            "outcome": "won",
            "content": "Migrated core portal with zero downtime.",
            "sector": "Financial Services",
            "client_nameable": False,
            "key_metrics": "99.99% uptime, +32% conversion",
            "accreditation_expiry": "2027-01-10",
            "service_ids": [1],
        }).json()
        self.assertEqual(kb["sector"], "Financial Services")
        self.assertFalse(kb["client_nameable"])
        self.assertEqual(kb["key_metrics"], "99.99% uptime, +32% conversion")
        self.assertEqual(kb["accreditation_expiry"], "2027-01-10")
