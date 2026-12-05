"""Automated test cases for the Barangay Request Hub API.

They run the real Flask app against a real PostgreSQL 16 server. Only the
third-party weather service is replaced by a local stand-in (FakeWeather).
"""
import base64, json, time, unittest

import jwt

from tests.helpers import (ORIGIN, SECRET, STAFF_CODE, FakeWeather, make_app,
                           make_database, reset_database)
import security as sec
import weather as wx
from app import create_app

GOOD = {"category": "Street light repair", "title": "Broken street light",
        "description": "The light near the corner of Rizal St. has been off for a week.",
        "location_text": "Rizal St. corner Mabini St."}
PW = "river-lantern-sunrise"


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wx = FakeWeather()

    @classmethod
    def tearDownClass(cls):
        cls.wx.stop()

    def setUp(self):
        self.wx.mode, self.wx.hits, self.wx.delay = "ok", 0, 0
        self.db = reset_database()
        self.app = make_app(self.db, self.wx.url)
        self.c = self.app.test_client()

    # helpers
    def reg(self, email="ana@example.com", name="Ana Reyes", pw=PW, code=None, client=None):
        body = {"email": email, "full_name": name, "password": pw}
        if code is not None:
            body["staff_code"] = code
        r = (client or self.c).post("/api/auth/register", json=body)
        return r

    def citizen(self, email="ana@example.com"):
        r = self.reg(email)
        self.assertEqual(r.status_code, 201, r.get_json())
        return {"Authorization": "Bearer " + r.get_json()["token"]}, r.get_json()["user"]

    def staff(self, email="staff@example.com"):
        r = self.reg(email, "Staff Person", code=STAFF_CODE)
        self.assertEqual(r.status_code, 201, r.get_json())
        return {"Authorization": "Bearer " + r.get_json()["token"]}, r.get_json()["user"]

    def file(self, headers, **over):
        r = self.c.post("/api/requests", json={**GOOD, **over}, headers=headers)
        self.assertEqual(r.status_code, 201, r.get_json())
        return r.get_json()["request"]


class FunctionalTests(Base):
    def test_TC01_register_citizen_returns_token_and_user(self):
        r = self.reg()
        self.assertEqual(r.status_code, 201)
        d = r.get_json()
        self.assertEqual(d["user"]["role"], "citizen")
        self.assertNotIn("password", json.dumps(d))
        self.assertEqual(sec.read_token(SECRET, d["token"])["sub"], str(d["user"]["id"]))

    def test_TC02_duplicate_email_is_rejected_ignoring_case(self):
        self.reg("ana@example.com")
        self.assertEqual(self.reg("ANA@Example.com").status_code, 409)

    def test_TC03_invalid_registration_fields_are_rejected(self):
        for kw in [dict(email="not-an-email"), dict(pw="short1"), dict(pw="only-fourteen-c"[:14]),
                   dict(pw="passwordpassword"), dict(pw="aaaaaaaaaaaaaaaaaaaa"),
                   dict(pw="x" * 129), dict(email="maria.santos@example.com", pw="maria.santos-2026"),
                   dict(name="A"), dict(name="Bad\x00Name")]:
            self.assertEqual(self.reg(**kw).status_code, 400, kw)
        self.assertEqual(self.c.post("/api/auth/register", json={"email": "a@b.co"}).status_code, 400)
        # no composition rules: a long, all-lowercase passphrase is fine (NIST SP 800-63B-4)
        self.assertEqual(self.reg("pass@example.com", pw="correct horse battery staple").status_code, 201)

    def test_TC04_login_works_and_wrong_credentials_look_identical(self):
        self.reg()
        ok = self.c.post("/api/auth/login", json={"email": "ANA@example.com", "password": PW})
        self.assertEqual(ok.status_code, 200)
        bad_pw = self.c.post("/api/auth/login", json={"email": "ana@example.com", "password": "wrong-pass-phrase-123"})
        no_user = self.c.post("/api/auth/login", json={"email": "who@example.com", "password": PW})
        self.assertEqual((bad_pw.status_code, no_user.status_code), (401, 401))
        self.assertEqual(bad_pw.get_json(), no_user.get_json())

    def test_TC05_me_requires_a_token(self):
        h, user = self.citizen()
        self.assertEqual(self.c.get("/api/auth/me", headers=h).get_json()["user"]["email"], "ana@example.com")
        self.assertEqual(self.c.get("/api/auth/me").status_code, 401)

    def test_TC06_citizen_files_request_with_weather_snapshot(self):
        h, _ = self.citizen()
        r = self.file(h)
        self.assertEqual(r["status"], "submitted")
        self.assertEqual(r["weather"]["summary"], "Light rain")
        self.assertEqual(r["weather"]["temperature_c"], 29.4)
        self.assertEqual(r["weather"]["source"], "open-meteo.com")

    def test_TC07_request_validation(self):
        h, _ = self.citizen()
        for over in [dict(category="Hacking"), dict(title="ab"), dict(title="x" * 101),
                     dict(description="too short"), dict(location_text="x"),
                     dict(title="line\nbreak title"), dict(title=123), dict(description="d" * 2001)]:
            r = self.c.post("/api/requests", json={**GOOD, **over}, headers=h)
            self.assertEqual(r.status_code, 400, over)

    def test_TC08_citizen_lists_only_own_requests(self):
        a, _ = self.citizen("a@example.com"); b, _ = self.citizen("b@example.com")
        self.file(a, title="A one"); self.file(a, title="A two"); self.file(b, title="B one")
        titles = [x["title"] for x in self.c.get("/api/requests", headers=a).get_json()["requests"]]
        self.assertEqual(sorted(titles), ["A one", "A two"])

    def test_TC09_staff_sees_all_with_filter_and_search(self):
        a, _ = self.citizen("a@example.com"); b, _ = self.citizen("b@example.com"); s, _ = self.staff()
        r1 = self.file(a, title="Flooded street"); self.file(b, title="Loud karaoke")
        self.c.patch(f"/api/requests/{r1['id']}/status", json={"status": "in_review"}, headers=s)
        allr = self.c.get("/api/requests", headers=s).get_json()["requests"]
        self.assertEqual(len(allr), 2)
        self.assertIn("citizen_name", allr[0])
        only = self.c.get("/api/requests?status=in_review", headers=s).get_json()["requests"]
        self.assertEqual([x["title"] for x in only], ["Flooded street"])
        found = self.c.get("/api/requests?q=KARAOKE", headers=s).get_json()["requests"]
        self.assertEqual([x["title"] for x in found], ["Loud karaoke"])

    def test_TC10_staff_updates_status_and_citizen_sees_history(self):
        h, _ = self.citizen(); s, staff = self.staff()
        rid = self.file(h)["id"]
        r = self.c.patch(f"/api/requests/{rid}/status", headers=s,
                         json={"status": "in_progress", "note": "Crew scheduled for Friday"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["request"]["status"], "in_progress")
        detail = self.c.get(f"/api/requests/{rid}", headers=h).get_json()["request"]
        self.assertEqual(detail["status"], "in_progress")
        self.assertEqual(detail["history"][0]["note"], "Crew scheduled for Friday")
        self.assertEqual(detail["history"][0]["staff_name"], "Staff Person")
        self.assertEqual((detail["history"][0]["old_status"], detail["history"][0]["new_status"]),
                         ("submitted", "in_progress"))

    def test_TC11_stats_count_by_status(self):
        h, _ = self.citizen(); s, _ = self.staff()
        ids = [self.file(h)["id"] for _ in range(3)]
        self.c.patch(f"/api/requests/{ids[0]}/status", json={"status": "resolved"}, headers=s)
        d = self.c.get("/api/stats", headers=s).get_json()
        self.assertEqual((d["total"], d["counts"]["submitted"], d["counts"]["resolved"]), (3, 2, 1))

    def test_TC12_finished_requests_cannot_be_changed_again(self):
        h, _ = self.citizen(); s, _ = self.staff()
        rid = self.file(h)["id"]
        self.assertEqual(self.c.patch(f"/api/requests/{rid}/status", json={"status": "in_review"}, headers=s).status_code, 200)
        self.assertEqual(self.c.patch(f"/api/requests/{rid}/status", json={"status": "in_review"}, headers=s).status_code, 409)
        self.assertEqual(self.c.patch(f"/api/requests/{rid}/status", json={"status": "rejected"}, headers=s).status_code, 200)
        self.assertEqual(self.c.patch(f"/api/requests/{rid}/status", json={"status": "in_progress"}, headers=s).status_code, 409)

    def test_TC13_bad_status_unknown_id_and_non_numeric_id(self):
        h, _ = self.citizen(); s, _ = self.staff()
        rid = self.file(h)["id"]
        self.assertEqual(self.c.patch(f"/api/requests/{rid}/status", json={"status": "done!"}, headers=s).status_code, 400)
        self.assertEqual(self.c.patch(f"/api/requests/{rid}/status", json={"status": "resolved", "note": "x" * 501}, headers=s).status_code, 400)
        self.assertEqual(self.c.get("/api/requests/9999", headers=s).status_code, 404)
        self.assertEqual(self.c.get("/api/requests/abc", headers=s).status_code, 404)
        self.assertEqual(self.c.patch("/api/requests/9999/status", json={"status": "resolved"}, headers=s).status_code, 404)

    def test_TC14_paging_parameters_are_clamped_or_rejected(self):
        h, _ = self.citizen()
        for i in range(3): self.file(h, title=f"Request {i}")
        self.assertEqual(len(self.c.get("/api/requests?limit=2", headers=h).get_json()["requests"]), 2)
        self.assertEqual(len(self.c.get("/api/requests?limit=2&offset=2", headers=h).get_json()["requests"]), 1)
        self.assertEqual(len(self.c.get("/api/requests?limit=9999", headers=h).get_json()["requests"]), 3)
        self.assertEqual(self.c.get("/api/requests?limit=abc", headers=h).status_code, 400)
        self.assertEqual(self.c.get("/api/requests?status=bogus", headers=h).status_code, 400)

    def test_TC15_schema_setup_can_run_twice_and_categories_are_listed(self):
        self.db.ensure_schema(); self.db.ensure_schema()
        d = self.c.get("/api/categories").get_json()
        self.assertIn("Flooding or drainage", d["categories"])
        self.assertEqual(d["statuses"][0], "submitted")


class SecurityTests(Base):
    def test_TC16_passwords_are_stored_as_salted_scrypt_hashes(self):
        self.reg("a@example.com"); self.reg("b@example.com")
        rows = self.db.query("SELECT password_hash FROM users ORDER BY id")
        h1, h2 = rows[0]["password_hash"], rows[1]["password_hash"]
        self.assertTrue(h1.startswith("scrypt$"))
        self.assertNotIn(PW, h1)
        self.assertNotEqual(h1, h2)                      # same password, different salt
        self.assertTrue(sec.verify_password(PW, h1))
        self.assertFalse(sec.verify_password("another-long-passphrase-9", h1))
        self.assertFalse(sec.verify_password(PW, "garbage"))

    def test_TC17_tampered_token_is_rejected(self):
        h, _ = self.citizen()
        token = h["Authorization"][7:]
        head, payload, sig = token.split(".")
        forged = json.loads(base64.urlsafe_b64decode(payload + "=="))
        forged["role"] = "staff"
        p2 = base64.urlsafe_b64encode(json.dumps(forged).encode()).decode().rstrip("=")
        r = self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {head}.{p2}.{sig}"})
        self.assertEqual(r.status_code, 401)

    def test_TC18_expired_token_is_rejected(self):
        _, user = self.citizen()
        old = jwt.encode({"sub": str(user["id"]), "iat": int(time.time()) - 7200,
                          "exp": int(time.time()) - 3600}, SECRET, algorithm="HS256")
        self.assertEqual(self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {old}"}).status_code, 401)

    def test_TC19_unsigned_alg_none_token_is_rejected(self):
        _, user = self.citizen()
        t = jwt.encode({"sub": str(user["id"]), "iat": int(time.time()), "exp": int(time.time()) + 600}, None, algorithm="none")
        self.assertEqual(self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {t}"}).status_code, 401)

    def test_TC20_token_signed_with_another_secret_is_rejected(self):
        _, user = self.citizen()
        t = sec.make_token("a-completely-different-secret-0123456789abcdef", user["id"], "staff", 60)
        self.assertEqual(self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {t}"}).status_code, 401)

    def test_TC21_token_of_a_deleted_user_stops_working(self):
        h, user = self.citizen()
        self.db.execute("DELETE FROM users WHERE id = %s", (user["id"],))
        self.assertEqual(self.c.get("/api/auth/me", headers=h).status_code, 401)

    def test_TC22_roles_are_enforced_on_every_protected_route(self):
        h, _ = self.citizen(); s, _ = self.staff()
        rid = self.file(h)["id"]
        self.assertEqual(self.c.patch(f"/api/requests/{rid}/status", json={"status": "resolved"}, headers=h).status_code, 403)
        self.assertEqual(self.c.get("/api/stats", headers=h).status_code, 403)
        self.assertEqual(self.c.post("/api/requests", json=GOOD, headers=s).status_code, 403)
        for method, path in [("get", "/api/requests"), ("post", "/api/requests"), ("get", "/api/stats"),
                             ("get", "/api/weather"), ("get", f"/api/requests/{rid}"),
                             ("patch", f"/api/requests/{rid}/status")]:
            self.assertEqual(getattr(self.c, method)(path).status_code, 401, path)

    def test_TC23_a_citizen_cannot_read_another_citizens_request(self):
        a, _ = self.citizen("a@example.com"); b, _ = self.citizen("b@example.com")
        rid = self.file(a)["id"]
        self.assertEqual(self.c.get(f"/api/requests/{rid}", headers=b).status_code, 404)
        self.assertEqual(self.c.get(f"/api/requests/{rid}", headers=a).status_code, 200)

    def test_TC24_staff_invitation_code_controls_staff_registration(self):
        self.assertEqual(self.reg("x@example.com", code="wrong-code").status_code, 403)
        self.assertEqual(self.reg("y@example.com", code=STAFF_CODE).get_json()["user"]["role"], "staff")
        open_app = make_app(self.db, self.wx.url, STAFF_INVITE_CODE="")
        r = self.reg("z@example.com", code="anything", client=open_app.test_client())
        self.assertEqual(r.status_code, 403)                # no code configured -> staff sign-up closed
        self.assertEqual(self.reg("w@example.com", code="").get_json()["user"]["role"], "citizen")

    def test_TC25_sql_injection_text_is_stored_as_plain_data(self):
        h, _ = self.citizen(); s, _ = self.staff()
        evil = "x'); DROP TABLE users; --"
        self.file(h, title=evil)
        r = self.c.post("/api/auth/login", json={"email": "' OR '1'='1", "password": "' OR '1'='1"})
        self.assertEqual(r.status_code, 401)
        found = self.c.get("/api/requests", query_string={"q": evil}, headers=s).get_json()["requests"]
        self.assertEqual(found[0]["title"], evil)
        self.assertEqual(self.c.get("/api/requests", query_string={"q": "%' OR 1=1 --"}, headers=s).get_json()["requests"], [])
        self.assertEqual(self.db.query("SELECT count(*)::int AS n FROM users")[0]["n"], 2)

    def test_TC26_login_attempts_are_rate_limited(self):
        app = make_app(self.db, self.wx.url, RATE_LIMIT_PER_MIN="5")
        c = app.test_client()
        self.reg(client=c)
        codes = [c.post("/api/auth/login", json={"email": "ana@example.com", "password": "wrong-pass-phrase-123"}).status_code
                 for _ in range(7)]
        self.assertEqual(codes[:4], [401] * 4)
        self.assertIn(429, codes)
        r = c.post("/api/auth/login", json={"email": "ana@example.com", "password": PW})
        self.assertEqual(r.status_code, 429)
        self.assertTrue(int(r.headers["Retry-After"]) >= 1)

    def test_TC27_security_headers_are_sent(self):
        r = self.c.get("/api/categories")
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertIn("default-src 'none'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertNotIn("Strict-Transport-Security", r.headers)
        https = self.c.get("/api/categories", headers={"X-Forwarded-Proto": "https"})
        self.assertIn("max-age=31536000", https.headers["Strict-Transport-Security"])

    def test_TC28_cors_only_allows_the_configured_origin(self):
        ok = self.c.get("/api/categories", headers={"Origin": ORIGIN})
        self.assertEqual(ok.headers["Access-Control-Allow-Origin"], ORIGIN)
        evil = self.c.get("/api/categories", headers={"Origin": "https://evil.example"})
        self.assertNotIn("Access-Control-Allow-Origin", evil.headers)
        pre = self.c.options("/api/requests", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"})
        self.assertEqual(pre.status_code, 204)
        self.assertIn("Authorization", pre.headers["Access-Control-Allow-Headers"])
        self.assertEqual(self.c.options("/api/requests", headers={"Origin": "https://evil.example"}).status_code, 403)

    def test_TC29_malformed_and_oversized_bodies_are_rejected(self):
        self.assertEqual(self.c.post("/api/auth/login", data="{not json", content_type="application/json").status_code, 400)
        self.assertEqual(self.c.post("/api/auth/login", json=[1, 2, 3]).status_code, 400)
        self.assertEqual(self.c.post("/api/auth/register", json={"email": "a@b.co", "full_name": "X" * 40000}).status_code, 413)

    def test_TC30_server_refuses_to_start_without_a_strong_jwt_secret(self):
        for secret in (None, "", "short"):
            env = {"ALLOWED_ORIGINS": ORIGIN}
            if secret is not None: env["JWT_SECRET"] = secret
            with self.assertRaises(RuntimeError):
                create_app(env=env, db=self.db)

    def test_TC31_database_rules_hold_even_if_the_api_is_bypassed(self):
        _, user = self.citizen()
        from db import DatabaseError
        with self.assertRaises(DatabaseError):
            self.db.execute("INSERT INTO requests (user_id,category,title,description,location_text,status) "
                            "VALUES (%s,'x','t','d','l','hacked')", (user["id"],))
        with self.assertRaises(DatabaseError):
            self.db.execute("INSERT INTO users (email,full_name,password_hash,role) VALUES ('r@x.co','R','h','admin')")

    def test_TC32_error_messages_do_not_leak_internals(self):
        bad = make_app(make_database("host=/tmp port=5999 user=nobody dbname=none connect_timeout=2"), self.wx.url)
        r = bad.test_client().post("/api/auth/login", json={"email": "a@b.co", "password": PW})
        self.assertEqual(r.status_code, 503)
        text = r.get_data(as_text=True)
        for leak in ("5999", "nobody", "Traceback", "psql", "host="):
            self.assertNotIn(leak, text)


class IntegrationTests(Base):
    def test_TC33_weather_is_fetched_once_and_cached(self):
        h, _ = self.citizen()
        self.file(h); self.file(h)
        self.assertEqual(self.wx.hits, 1)

    def test_TC34_request_is_still_saved_when_the_weather_service_fails(self):
        self.wx.mode = "error"
        h, _ = self.citizen()
        r = self.file(h)
        self.assertIsNone(r["weather"])
        self.assertEqual(r["status"], "submitted")

    def test_TC35_bad_weather_answers_are_ignored(self):
        for mode in ("garbage", "range"):
            self.wx.mode = mode
            self.assertIsNone(wx.fetch_current(self.wx.url, "14.1", "121.1"), mode)

    def test_TC41_backup_weather_source_is_used_when_the_primary_is_rate_limited(self):
        backup = FakeWeather("met")
        try:
            self.wx.mode = "429"
            got = wx.fetch_current(self.wx.url, "14.1", "121.1", backup_url=backup.url)
            self.assertEqual(got["source"], "met.no")
            self.assertEqual(got["summary"], "Light rain")
            self.assertEqual(got["temperature_c"], 27.1)
            self.assertEqual(got["wind_kmh"], 10.8)
            app = make_app(self.db, self.wx.url, WEATHER_BACKUP_URL=backup.url)
            c = app.test_client()
            self.assertEqual(c.post("/api/auth/register", json={"email": "wanda@x.co", "full_name": "Wanda Cruz",
                             "password": PW}).status_code, 201)
            h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"email": "wanda@x.co",
                 "password": PW}).get_json()["token"]}
            self.assertEqual(c.get("/api/weather", headers=h).get_json()["weather"]["source"], "met.no")
        finally:
            backup.stop()

    def test_TC42_no_weather_when_both_sources_fail(self):
        backup = FakeWeather("met")
        try:
            self.wx.mode = backup.mode = "429"
            self.assertIsNone(wx.fetch_current(self.wx.url, "14.1", "121.1", backup_url=backup.url))
        finally:
            backup.stop()

    def test_TC43_a_failing_source_is_not_hammered(self):
        self.wx.mode = "429"
        app = make_app(self.db, self.wx.url)
        c = app.test_client()
        c.post("/api/auth/register", json={"email": "nina@x.co", "full_name": "Nina Cruz", "password": PW})
        h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"email": "nina@x.co",
             "password": PW}).get_json()["token"]}
        for _ in range(5):
            self.assertIsNone(c.get("/api/weather", headers=h).get_json()["weather"])
        self.assertEqual(self.wx.hits, 1)

    def test_TC36_slow_weather_service_times_out(self):
        self.wx.delay = 1.0
        start = time.time()
        self.assertIsNone(wx.fetch_current(self.wx.url, "14.1", "121.1", timeout=0.3))
        self.assertLess(time.time() - start, 0.9)

    def test_TC37_weather_endpoint_needs_login_and_returns_the_snapshot(self):
        self.assertEqual(self.c.get("/api/weather").status_code, 401)
        h, _ = self.citizen()
        d = self.c.get("/api/weather", headers=h).get_json()["weather"]
        self.assertEqual((d["summary"], d["wind_kmh"]), ("Light rain", 12.5))

    def test_TC38_stale_weather_is_used_when_the_service_goes_down(self):
        app = make_app(self.db, self.wx.url, WEATHER_TTL_S="0")
        c = app.test_client(); h, _ = self.citizen()
        first = c.get("/api/weather", headers=h).get_json()["weather"]
        self.wx.mode = "error"
        again = c.get("/api/weather", headers=h).get_json()["weather"]
        self.assertEqual(first, again)

    def test_TC39_health_reports_database_state(self):
        self.assertEqual(self.c.get("/api/health").get_json(), {"status": "ok", "database": True})
        down = make_app(make_database("host=/tmp port=5999 user=nobody dbname=none connect_timeout=2"), self.wx.url)
        self.assertEqual(down.test_client().get("/api/health").get_json(), {"status": "ok", "database": False})

    def test_TC40_full_journey_citizen_to_staff_to_citizen(self):
        a, _ = self.citizen(); s, _ = self.staff()
        rid = self.file(a, category="Flooding or drainage", title="Canal overflow")["id"]
        self.c.patch(f"/api/requests/{rid}/status", json={"status": "in_review", "note": "Inspecting"}, headers=s)
        self.c.patch(f"/api/requests/{rid}/status", json={"status": "resolved", "note": "Canal cleared"}, headers=s)
        d = self.c.get(f"/api/requests/{rid}", headers=a).get_json()["request"]
        self.assertEqual(d["status"], "resolved")
        self.assertEqual([h["new_status"] for h in d["history"]], ["in_review", "resolved"])
        self.assertEqual(self.db.query("SELECT count(*)::int AS n FROM request_updates")[0]["n"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
