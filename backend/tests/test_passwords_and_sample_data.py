"""Changing and resetting passwords, starting without sample data, and refusing values the database can't hold."""

import hashlib
import json
import os
import subprocess
import sys
import time
from unittest.mock import patch

from fastapi.testclient import TestClient

import app.database as app_db
from app.main import app
from app.models import SEED_KB_DOCUMENTS, SEED_PRICE_ITEMS
from app.services.auth import is_easy_to_guess
from tests.test_review_and_input_safety import PASSWORD, ROOT, _AppTest

NEW_PASSWORD = "AnotherPassword456!"


class TestPasswords(_AppTest):
    def setUp(self):
        super().setUp()
        self.use_logins("editor", "viewer")
        self.other = TestClient(app, raise_server_exceptions=False)  # a second device

    def _sign_in(self, client, role, password=PASSWORD):
        return client.post("/api/auth/login", json={"email": f"{role}@ex.com", "password": password}).status_code

    def _signed_in(self, client):
        return client.get("/api/rfps").status_code == 200

    def _link(self, role):
        users = {u["email"]: u["id"] for u in self.client.get("/api/auth/users").json()}
        res = self.client.post(f"/api/auth/users/{users[f'{role}@ex.com']}/password-reset")
        self.assertEqual(res.status_code, 201)
        return res.json()["token"]

    def _reset(self, client, token, password=NEW_PASSWORD):
        return client.post("/api/auth/password-reset", json={"token": token, "password": password}).status_code

    def test_changing_a_password_needs_the_old_one_and_signs_out_other_devices(self):
        self.login("editor")
        self.assertEqual(self._sign_in(self.other, "editor"), 200)

        def change(current, new):
            return self.client.post("/api/auth/password", json={"current_password": current, "new_password": new}).status_code

        self.assertEqual(change("wrong", NEW_PASSWORD), 400)
        self.assertEqual(change(PASSWORD, "short"), 422)
        self.assertTrue(self._signed_in(self.other))
        self.assertEqual(change(PASSWORD, NEW_PASSWORD), 200)
        self.assertTrue(self._signed_in(self.client))
        self.assertFalse(self._signed_in(self.other))
        self.assertEqual(self._sign_in(self.other, "editor"), 401)
        self.assertEqual(self._sign_in(self.other, "editor", NEW_PASSWORD), 200)

    def test_an_unattended_browser_cannot_be_used_to_guess_the_password(self):
        self.login("editor")
        body = {"current_password": "wrong", "new_password": NEW_PASSWORD}
        self.assertEqual([self.client.post("/api/auth/password", json=body).status_code for _ in range(9)], [400] * 8 + [429])

    def test_changing_a_password_needs_a_sign_in(self):
        body = {"current_password": PASSWORD, "new_password": NEW_PASSWORD}
        self.assertEqual(self.other.post("/api/auth/password", json=body).status_code, 401)

    def test_a_reset_link_works_once_and_ends_every_session(self):
        self.assertEqual(self._sign_in(self.other, "editor"), 200)
        token = self._link("editor")
        self.assertTrue(self._signed_in(self.other))  # nothing changes until the link is used

        phone = TestClient(app, raise_server_exceptions=False)
        check = phone.post("/api/auth/password-reset/check", json={"token": token})
        self.assertEqual((check.status_code, check.json()), (200, {"email": "editor@ex.com"}))
        self.assertEqual(self._reset(phone, token, "short"), 422)
        self.assertEqual(self._reset(phone, token), 200)
        self.assertEqual(phone.get("/api/auth/status").json()["user"]["email"], "editor@ex.com")
        self.assertFalse(self._signed_in(self.other))
        self.assertEqual(self._reset(self.other, token), 400)
        self.assertEqual(self._sign_in(self.other, "editor"), 401)
        self.assertEqual(self._sign_in(self.other, "editor", NEW_PASSWORD), 200)

    def test_only_the_newest_link_works_and_only_until_it_expires(self):
        first, second = self._link("editor"), self._link("editor")
        self.assertEqual(self._reset(self.other, first), 400)
        with patch("app.services.auth.time.time", return_value=time.time() + 60 * 60 * 24 + 5):
            self.assertEqual(self._reset(self.other, second), 400)
        self.assertEqual(self._reset(self.other, second), 200)

    def test_changing_the_password_cancels_a_waiting_link(self):
        token = self._link("editor")
        self.login("editor")
        self.client.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD})
        self.assertEqual(self._reset(self.other, token), 400)

    def test_only_administrators_can_create_links_and_the_token_is_not_stored(self):
        token = self._link("viewer")
        with app_db.get_db_context(self.db_path) as conn:
            self.assertNotIn(token, "\n".join(conn.iterdump()))
        self.assertEqual(self.client.post("/api/auth/users/999/password-reset").status_code, 404)
        self.login("editor")
        self.assertEqual(self.client.post("/api/auth/users/1/password-reset").status_code, 403)

    def test_passwords_stay_with_the_sign_in_provider_when_there_is_one(self):
        token = self._link("editor")
        with patch.dict(os.environ, {"AUTH_MODE": "okta", "OKTA_ISSUER": "https://login.ex.com"}):
            self.assertEqual(self._reset(self.other, token), 400)

    def test_the_server_command_makes_a_working_link(self):
        env = {**os.environ, "DATABASE_PATH": self.db_path}
        run = lambda email: subprocess.run([sys.executable, "-m", "app.reset_password", email], cwd=ROOT / "backend", env=env, capture_output=True, text=True)
        self.assertEqual(run("nobody@ex.com").returncode, 1)
        done = run("Admin@ex.com")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self._reset(self.other, done.stdout.strip().rsplit("/", 1)[1]), 200)


    def test_easy_passwords_are_refused_wherever_one_is_chosen(self):
        for easy in (
            "password", "Password1!", "P@ssw0rd2026", "12345678", "01011990", "83749201", "qwertyuiop", "Qwerty123!", "1q2w3e4r!", "abcd1234",
            "aaaaaaaa", "1212121212", "Summer2026!", "letmein99", "$unshine", "admin-password", "hunter2-hunter2", "trustno1!!", "!@#$%^&*",
        ):
            self.assertTrue(is_easy_to_guess(easy), easy)
        for mine in ("Morgan2026!", "morgan.lee1", "Fernhill99", "leepassword1"):
            self.assertTrue(is_easy_to_guess(mine, "morgan.lee@fernhill.example", "Morgan Lee"), mine)
            self.assertFalse(is_easy_to_guess("copper-violin-harbour", "morgan.lee@fernhill.example", "Morgan Lee"))
        for good in (PASSWORD, NEW_PASSWORD, "copper violin harbour", "x7Kq92mZ", "summer cheese banana freedom", "пароль-зелёный-чай", "849302857163"):
            self.assertFalse(is_easy_to_guess(good), good)

        easy = "Password123!"
        new_user = {"email": "new@ex.com", "role": "viewer", "password": easy}
        self.assertEqual(self.client.post("/api/auth/users", json=new_user).status_code, 422)
        token = self._link("viewer")
        self.assertEqual(self._reset(self.other, token, easy), 422)
        self.assertEqual(self._reset(self.other, token), 200)  # the link was not used up
        self.login("editor")
        for _ in range(9):  # choosing a poor password is not a wrong guess, so it never blocks anyone
            res = self.client.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": easy})
            self.assertEqual(res.status_code, 422)
        self.assertIn("too easy to guess", res.json()["detail"])
        self.assertEqual(self._sign_in(self.other, "editor"), 200)

    def test_the_first_administrator_cannot_have_an_easy_password(self):
        with app_db.get_db_context() as conn:
            conn.execute("DELETE FROM users;")
        fresh = TestClient(app, raise_server_exceptions=False)
        body = {"email": "boss@ex.com", "password": "Welcome2026!"}
        self.assertEqual(fresh.post("/api/auth/bootstrap", json=body).status_code, 422)
        self.assertEqual(fresh.post("/api/auth/bootstrap", json={**body, "password": PASSWORD}).status_code, 201)

    def _store_hash(self, email, value):
        with app_db.get_db_context() as conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE email = ?;", (value, email))

    def _stored_hash(self, email):
        with app_db.get_db_context() as conn:
            return conn.execute("SELECT password_hash FROM users WHERE email = ?;", (email,)).fetchone()[0]

    def test_older_hashes_still_work_and_are_strengthened_at_sign_in(self):
        salt = b"s" * 16
        older = f"scrypt$16384$8$1${salt.hex()}${hashlib.scrypt(PASSWORD.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32).hex()}"
        self._store_hash("editor@ex.com", older)
        self.assertEqual(self._sign_in(self.other, "editor", "wrong"), 401)
        self.assertEqual(self._stored_hash("editor@ex.com"), older)
        self.assertEqual(self._sign_in(self.other, "editor"), 200)
        stronger = self._stored_hash("editor@ex.com")
        self.assertTrue(stronger.startswith("scrypt$16384$8$5$"))
        self.assertTrue(self._signed_in(self.other))
        self.assertEqual(self._sign_in(self.other, "editor"), 200)
        self.assertEqual(self._stored_hash("editor@ex.com"), stronger)

    def test_a_wrong_password_takes_the_same_work_whoever_it_is_for(self):
        self._store_hash("editor@ex.com", f"scrypt$16384$8$1${'00' * 16}${'00' * 32}")
        self._store_hash("viewer@ex.com", "")
        for who in ("editor", "viewer", "admin", "nobody"):  # older hash, no password, current hash, no such account
            with patch("app.services.auth.hashlib.scrypt", wraps=hashlib.scrypt) as scrypt:
                self.assertEqual(self._sign_in(self.other, who, "wrong"), 401)
            self.assertEqual(sum(call.kwargs["p"] for call in scrypt.call_args_list), 5, who)
            self.assertEqual({call.kwargs["n"] for call in scrypt.call_args_list}, {2**14}, who)

    def test_backups_can_only_be_read_by_the_account_that_made_them(self):
        def run(*args):
            done = subprocess.run([sys.executable, str(ROOT / "scripts" / "backup.py"), *args], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)

        def mode(path):
            return oct(os.stat(path).st_mode & 0o777)

        out, back = os.path.join(self._tmp.name, "backups"), os.path.join(self._tmp.name, "restored")
        env = {**os.environ, "DATABASE_PATH": self.db_path, "UPLOAD_DIR": os.path.join(self._tmp.name, "none")}
        run("backup", "--out", out)
        archive = os.path.join(out, os.listdir(out)[0])
        self.assertEqual((mode(out), mode(archive)), ("0o700", "0o600"))
        env.update(DATABASE_PATH=os.path.join(back, "rfp.db"), UPLOAD_DIR=os.path.join(back, "uploads"))
        run("restore", "--archive", archive)
        self.assertEqual(mode(env["DATABASE_PATH"]), "0o600")


class TestSampleData(_AppTest):
    def _counts(self):
        return len(self.client.get("/api/pricing").json()), len(self.client.get("/api/kb").json())

    def _new_install(self, **env):
        path = os.path.join(self._tmp.name, f"new-{len(os.listdir(self._tmp.name))}.db")
        with patch.dict(os.environ, {"LOAD_SAMPLE_DATA": "", **env}):
            app_db.init_db(path)
        app_db.DATABASE_PATH = path
        return (*self._counts(), self.client.get("/api/settings").json()["trial_mode"])

    def test_only_a_trial_install_starts_with_sample_data(self):
        samples = (len(SEED_PRICE_ITEMS), len(SEED_KB_DOCUMENTS), True)
        self.assertEqual(self._new_install(APP_ENV="production"), (0, 0, False))
        self.assertEqual(self._new_install(APP_ENV="production", LOAD_SAMPLE_DATA="1"), samples)
        self.assertEqual(self._new_install(APP_ENV="development"), samples)
        self.assertEqual(self._new_install(APP_ENV="development", LOAD_SAMPLE_DATA="0"), (0, 0, False))

    def test_removing_samples_keeps_your_own_and_edited_items(self):
        self.client.put("/api/pricing/1", json={"amount": 999})
        mine = self.client.post("/api/kb", json={"title": "Ours", "content": "Our own case study.", "type": "case_study"}).json()["id"]
        res = self.client.delete("/api/settings/sample-data")
        self.assertEqual(res.json(), {"prices": len(SEED_PRICE_ITEMS) - 1, "documents": len(SEED_KB_DOCUMENTS)})
        self.assertEqual([p["amount"] for p in self.client.get("/api/pricing").json()], [999])
        self.assertEqual([d["id"] for d in self.client.get("/api/kb").json()], [mine])
        self.assertFalse(self.client.get("/api/settings").json()["trial_mode"])

    def test_deleted_items_stay_deleted_after_a_restart(self):
        self.client.delete("/api/settings/sample-data")
        service = self.client.post("/api/services", json={"name": "Temporary"}).json()["id"]
        for sid in [s["id"] for s in self.client.get("/api/services").json() if s["id"] != service]:
            self.client.delete(f"/api/services/{sid}")
        before = (self._counts(), self.client.get("/api/services").json())
        app_db.init_db(self.db_path)
        self.assertEqual((self._counts(), self.client.get("/api/services").json()), before)
        self.assertEqual(before[0], (0, 0))
        # Samples can still be loaded by hand, without the prices whose service is gone.
        self.assertEqual(self.client.post("/api/kb/seed").status_code, 201)
        self.assertEqual(self.client.post("/api/pricing/seed").status_code, 201)
        self.assertEqual(self._counts(), (0, len(SEED_KB_DOCUMENTS)))

    def test_only_leads_can_remove_samples(self):
        self.use_logins("editor", "brand_lead")
        self.login("editor")
        self.assertEqual(self.client.delete("/api/settings/sample-data").status_code, 403)
        self.login("brand_lead")
        self.assertEqual(self.client.delete("/api/settings/sample-data").status_code, 200)


class TestValuesTheDatabaseCannotHold(_AppTest):
    def test_they_are_refused_and_nothing_is_saved(self):
        rid = self.client.post("/api/rfps", json={"client_name": "Harbour"}).json()["id"]
        sid = self.client.post(f"/api/rfps/{rid}/sections", json={"heading": "Intro"}).json()["id"]
        line = self.client.post(f"/api/rfps/{rid}/pricing/lines", json={"description": "Build", "unit": "fixed", "master_amount": 1}).json()["lines"][0]["id"]
        huge = 10**30
        bad = [
            ("post", "/api/rfps", {"client_name": "x", "status": "nonsense"}),
            ("post", "/api/rfps", {"client_name": "x", "services": [huge]}),
            ("post", "/api/rfps", {"client_name": "x", "services": [987654]}),
            ("put", f"/api/rfps/{rid}", {"client_name": "\ud800"}),
            ("post", f"/api/rfps/{rid}/notes", {"raw_content": "\ud800"}),
            ("post", f"/api/rfps/{rid}/notes", {"raw_content": "x", "section_id": []}),
            ("post", f"/api/rfps/{rid}/notes", {"raw_content": "x", "section_id": huge}),
            ("post", f"/api/rfps/{rid}/comments", {"body": "x", "section_id": 987654}),
            ("put", f"/api/rfps/{rid}/sections/reorder", {"section_ids": 5}),
            ("put", f"/api/rfps/{rid}/sections/reorder", {"section_ids": [sid, huge]}),
            ("put", f"/api/rfps/{rid}/sections/{sid}", {"heading": "\ud800"}),
            ("put", f"/api/rfps/{rid}/pricing/lines/{line}", {"quantity": None}),
            ("put", f"/api/rfps/{rid}/pricing/lines/{line}", {"unit": None}),
            ("post", "/api/pricing", {"service_id": huge, "description": "x", "unit": "fixed", "amount": 1}),
            ("put", "/api/settings", {"generation_model": None}),
        ]

        def everything():
            return [self.client.get(p).json() for p in ("/api/rfps", f"/api/rfps/{rid}", f"/api/rfps/{rid}/notes", f"/api/rfps/{rid}/pricing", "/api/pricing", "/api/settings")]

        before = everything()
        for method, path, body in bad:
            with self.subTest(path=path, body=str(body)[:80].encode("ascii", "replace")):
                res = getattr(self.client, method)(path, content=json.dumps(body), headers={"Content-Type": "application/json"})
                self.assertIn(res.status_code, (400, 404, 422), res.text[:200])
        self.assertEqual(everything(), before)

    def test_impossible_file_names_are_not_found(self):
        script = (
            "from fastapi.testclient import TestClient; from app.main import app; c = TestClient(app, raise_server_exceptions=False); "
            "print([c.get(p).status_code for p in ('/assets/a.js', '/assets/%00', '/assets/' + 'x' * 5000, '/%00', '/' + 'x' * 5000)])"
        )
        site = os.path.join(self._tmp.name, "site")
        os.makedirs(os.path.join(site, "assets"))
        for name in ("index.html", "assets/a.js"):
            with open(os.path.join(site, name), "w") as f:
                f.write("hello")
        env = {**os.environ, "DATABASE_PATH": self.db_path, "STATIC_DIR": site, "SERVE_FRONTEND": "1"}
        done = subprocess.run([sys.executable, "-c", script], cwd=ROOT / "backend", env=env, capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), "[200, 404, 404, 200, 200]", done.stderr[-600:])

    def test_an_unclear_answer_about_naming_a_client_counts_as_no(self):
        for answer, expected in (("true", True), ("maybe", False), ("false", False), (None, True)):
            data = {"title": f"Case {answer}", "type": "case_study"} | ({"client_nameable": answer} if answer else {})
            res = self.client.post("/api/kb/upload", data=data, files={"file": ("a.txt", b"Work we did for a client.", "text/plain")})
            self.assertEqual((res.status_code, res.json()["client_nameable"]), (201, expected), answer)
