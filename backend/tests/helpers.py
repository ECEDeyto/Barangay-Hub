import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app          # noqa: E402
from db import Database             # noqa: E402
from tests.pgshim import Connection # noqa: E402

ADMIN_DSN = os.environ.get("TEST_PG_ADMIN_DSN", "host=/tmp port=5544 user=pgtest dbname=postgres")
TEST_DSN = os.environ.get("TEST_PG_DSN", "host=/tmp port=5544 user=pgtest dbname=barangay_test")
SECRET = "unit-test-secret-which-is-long-enough-1234567890"
STAFF_CODE = "BRGY-STAFF-2026"
ORIGIN = "https://ecedeyto.github.io"


def make_database(dsn=TEST_DSN):
    return Database(connect=lambda: Connection(dsn))


def reset_database():
    """Fresh, empty tables in the real PostgreSQL test database (created by run_tests.sh)."""
    db = make_database()
    db.ensure_schema()
    db.execute("TRUNCATE request_updates, requests, users RESTART IDENTITY CASCADE")
    return db


class FakeWeather:
    """A tiny local stand-in for api.open-meteo.com (the sandbox has no internet)."""

    def __init__(self, kind="open-meteo"):
        self.mode, self.hits, self.delay = "ok", 0, 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits += 1
                if outer.delay: time.sleep(outer.delay)
                if outer.mode == "error":
                    self.send_response(500); self.end_headers(); return
                if outer.mode == "429":
                    self.send_response(429); self.end_headers(); return
                if kind == "met":
                    payload = json.dumps({"properties": {"timeseries": [{"time": "2026-12-05T12:00:00Z", "data": {
                        "instant": {"details": {"air_temperature": 27.1, "wind_speed": 3.0}},
                        "next_1_hours": {"summary": {"symbol_code": "lightrain_day"},
                                         "details": {"precipitation_amount": 0.4}}}}]}}).encode()
                elif outer.mode == "garbage":
                    payload = b"<html>not json</html>"
                elif outer.mode == "range":
                    payload = json.dumps({"current": {"temperature_2m": 9999, "precipitation": 0,
                                                      "weather_code": 1, "wind_speed_10m": 1}}).encode()
                else:
                    payload = json.dumps({"current": {"time": "2026-12-05T10:00", "temperature_2m": 29.4,
                                                      "precipitation": 1.2, "weather_code": 61,
                                                      "wind_speed_10m": 12.5}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers(); self.wfile.write(payload)

            def log_message(self, *a): pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/forecast"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self): self.server.shutdown()


def make_app(db, weather_url, **extra):
    env = {"JWT_SECRET": SECRET, "STAFF_INVITE_CODE": STAFF_CODE, "ALLOWED_ORIGINS": ORIGIN,
           "RATE_LIMIT_PER_MIN": "1000", "WEATHER_URL": weather_url, "WEATHER_BACKUP_URL": ""}
    env.update(extra)
    return create_app(env=env, db=db)
