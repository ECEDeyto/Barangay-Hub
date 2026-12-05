"""Barangay Request Hub - self-developed REST API (Flask).

Systems it joins: web client (static site) <-> this API <-> PostgreSQL (cloud),
plus one third-party service (Open-Meteo weather).
"""
import hmac, json, logging, os, threading
from functools import wraps

from flask import Flask, g, jsonify, request

import security as sec
import weather as wx
from db import Database, DatabaseError

log = logging.getLogger("barangay")


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def create_app(env=None, db=None, weather_fetch=None):
    env = dict(os.environ if env is None else env)
    secret = env.get("JWT_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET must be set and at least 32 characters long")

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024
    app.json.sort_keys = False

    origins = {o.strip() for o in env.get("ALLOWED_ORIGINS", "").split(",") if o.strip()}
    staff_code = env.get("STAFF_INVITE_CODE", "")
    ttl = int(env.get("TOKEN_TTL_MIN", "120"))
    limiter = sec.RateLimiter(int(env.get("RATE_LIMIT_PER_MIN", "10")))
    trust_proxy = env.get("TRUST_PROXY", "0") == "1"
    database = db or Database(env.get("DATABASE_URL"))

    if weather_fetch is None:
        url = env.get("WEATHER_URL", "https://api.open-meteo.com/v1/forecast")
        lat, lon = env.get("WEATHER_LAT", "14.1078"), env.get("WEATHER_LON", "121.1414")
        backup = env.get("WEATHER_BACKUP_URL", "https://api.met.no/weatherapi/locationforecast/2.0/compact")
        weather_fetch = lambda: wx.fetch_current(url, lat, lon, backup_url=backup or None)
    weather = wx.CachedWeather(weather_fetch, ttl=int(env.get("WEATHER_TTL_S", "600")))

    # ---- schema is created on first use, so a cold database never blocks startup ----
    schema = {"ready": env.get("AUTO_MIGRATE", "1") != "1", "lock": threading.Lock()}

    def ensure_schema():
        if schema["ready"]:
            return
        with schema["lock"]:
            if not schema["ready"]:
                database.ensure_schema()
                schema["ready"] = True

    # ---- helpers ----
    def fail(status, message, **headers):
        resp = jsonify({"error": message})
        resp.status_code = status
        for k, v in headers.items():
            resp.headers[k.replace("_", "-")] = str(v)
        return resp

    def client_ip():
        if trust_proxy:
            forwarded = request.headers.get("X-Forwarded-For", "")
            if forwarded:
                return forwarded.split(",")[0].strip()
        return request.remote_addr or "unknown"

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise sec.ValidationError("request body must be a JSON object")
        return data

    def public_user(row):
        return {"id": row["id"], "email": row["email"], "full_name": row["full_name"],
                "role": row["role"]}

    def request_json(row, history=None):
        out = {"id": row["id"], "category": row["category"], "title": row["title"],
               "description": row["description"], "location_text": row["location_text"],
               "status": row["status"], "weather": row.get("weather"),
               "created_at": _iso(row["created_at"]), "updated_at": _iso(row["updated_at"])}
        if "citizen_name" in row:
            out["citizen_name"] = row["citizen_name"]
        if history is not None:
            out["history"] = [{"old_status": h["old_status"], "new_status": h["new_status"],
                               "note": h["note"], "staff_name": h["staff_name"],
                               "created_at": _iso(h["created_at"])} for h in history]
        return out

    def auth(role=None):
        def wrap(fn):
            @wraps(fn)
            def inner(*a, **kw):
                header = request.headers.get("Authorization", "")
                if not header.startswith("Bearer "):
                    return fail(401, "Authentication required")
                payload = sec.read_token(secret, header[7:].strip())
                if payload is None or not str(payload["sub"]).isdigit():
                    return fail(401, "Invalid or expired token")
                rows = database.query(
                    "SELECT id, email, full_name, role FROM users WHERE id = %s",
                    (int(payload["sub"]),))
                if not rows:
                    return fail(401, "Invalid or expired token")
                g.user = rows[0]
                if role and g.user["role"] != role:
                    return fail(403, "You are not allowed to do this")
                return fn(*a, **kw)
            return inner
        return wrap

    # ---- cross-cutting: CORS, security headers, schema, error mapping ----
    @app.before_request
    def before():
        origin = request.headers.get("Origin")
        if request.method == "OPTIONS":
            return ("", 204) if origin in origins else ("", 403)
        if request.path.startswith("/api/") and request.path != "/api/health":
            ensure_schema()

    @app.after_request
    def after(resp):
        origin = request.headers.get("Origin")
        if origin and origin in origins:
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, OPTIONS"
            resp.headers["Access-Control-Max-Age"] = "600"
        resp.headers["Vary"] = "Origin"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        resp.headers["Cache-Control"] = "no-store"
        proto = request.headers.get("X-Forwarded-Proto", request.scheme)
        if proto == "https":
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return resp

    @app.errorhandler(sec.ValidationError)
    def _bad(e): return fail(400, str(e))

    @app.errorhandler(DatabaseError)
    def _db(e):
        log.error("database error: %s", e)
        return fail(503, "Database unavailable, please try again")

    @app.errorhandler(404)
    def _nf(e): return fail(404, "Not found")

    @app.errorhandler(405)
    def _na(e): return fail(405, "Method not allowed")

    @app.errorhandler(413)
    def _big(e): return fail(413, "Request body too large")

    @app.errorhandler(Exception)
    def _any(e):
        if hasattr(e, "code") and isinstance(e.code, int) and e.code < 500:
            return fail(e.code, getattr(e, "name", "Error"))
        log.exception("unhandled error")
        return fail(500, "Internal server error")

    # ---- routes: auth ----
    @app.get("/api/health")
    def health():
        try:
            database.query("SELECT 1 AS ok")
            ok = True
        except DatabaseError:
            ok = False
        return jsonify({"status": "ok", "database": ok})

    @app.post("/api/auth/register")
    def register():
        if not limiter.allow(f"reg:{client_ip()}"):
            return fail(429, "Too many attempts, wait a minute", Retry_After=limiter.retry_after(f"reg:{client_ip()}"))
        data = body()
        email = sec.clean_email(data.get("email"))
        name = sec.clean_text(data.get("full_name"), "full_name", 2, 80)
        password = sec.clean_password(data.get("password"), email)
        role = "citizen"
        code = data.get("staff_code")
        if code not in (None, ""):
            if not (isinstance(code, str) and staff_code and hmac.compare_digest(code, staff_code)):
                return fail(403, "Invalid staff invitation code")
            role = "staff"
        rows = database.query(
            "INSERT INTO users (email, full_name, password_hash, role) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (email) DO NOTHING RETURNING id, email, full_name, role",
            (email, name, sec.hash_password(password), role))
        if not rows:
            return fail(409, "That e-mail is already registered")
        user = rows[0]
        return jsonify({"token": sec.make_token(secret, user["id"], role, ttl),
                        "user": public_user(user)}), 201

    @app.post("/api/auth/login")
    def login():
        data = body()
        email = data.get("email")
        password = data.get("password")
        if not isinstance(email, str) or not isinstance(password, str) or len(password) > 128:
            raise sec.ValidationError("email and password are required")
        email = email.strip().lower()[:254]
        for key in (f"login-ip:{client_ip()}", f"login-mail:{email}"):
            if not limiter.allow(key):
                return fail(429, "Too many attempts, wait a minute", Retry_After=limiter.retry_after(key))
        rows = database.query(
            "SELECT id, email, full_name, role, password_hash FROM users WHERE email = %s", (email,))
        stored = rows[0]["password_hash"] if rows else sec.DUMMY_HASH
        valid = sec.verify_password(password, stored)
        if not rows or not valid:
            return fail(401, "Wrong e-mail or password")
        user = rows[0]
        return jsonify({"token": sec.make_token(secret, user["id"], user["role"], ttl),
                        "user": public_user(user)})

    @app.get("/api/auth/me")
    @auth()
    def me():
        return jsonify({"user": public_user(g.user)})

    # ---- routes: weather (third-party integration) ----
    @app.get("/api/weather")
    @auth()
    def current_weather():
        return jsonify({"weather": weather.get()})

    # ---- routes: requests ----
    @app.post("/api/requests")
    @auth("citizen")
    def create_request():
        data = body()
        category = data.get("category")
        if category not in sec.CATEGORIES:
            raise sec.ValidationError("category is not valid")
        title = sec.clean_text(data.get("title"), "title", 3, 100)
        description = sec.clean_text(data.get("description"), "description", 10, 2000, multiline=True)
        location = sec.clean_text(data.get("location_text"), "location_text", 3, 200)
        snapshot = weather.get()  # may be None; never blocks the request
        rows = database.query(
            "INSERT INTO requests (user_id, category, title, description, location_text, weather) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb) RETURNING *",
            (g.user["id"], category, title, description, location,
             json.dumps(snapshot) if snapshot else None))
        return jsonify({"request": request_json(rows[0], history=[])}), 201

    @app.get("/api/requests")
    @auth()
    def list_requests():
        status = request.args.get("status")
        if status and status not in sec.STATUSES:
            raise sec.ValidationError("status filter is not valid")
        q = (request.args.get("q") or "").strip()[:100]
        try:
            limit = min(max(int(request.args.get("limit", 20)), 1), 50)
            offset = max(int(request.args.get("offset", 0)), 0)
        except ValueError:
            raise sec.ValidationError("limit and offset must be whole numbers")
        sql = ("SELECT r.*, u.full_name AS citizen_name FROM requests r JOIN users u ON u.id = r.user_id "
               "WHERE (%s OR r.user_id = %s) AND (%s::text IS NULL OR r.status = %s) "
               "AND (%s = '' OR position(lower(%s) in lower(r.title)) > 0) "
               "ORDER BY r.created_at DESC, r.id DESC LIMIT %s OFFSET %s")
        rows = database.query(sql, (g.user["role"] == "staff", g.user["id"], status, status,
                                    q, q, limit, offset))
        return jsonify({"requests": [request_json(r) for r in rows]})

    def load_request(rid):
        rows = database.query(
            "SELECT r.*, u.full_name AS citizen_name FROM requests r JOIN users u ON u.id = r.user_id "
            "WHERE r.id = %s AND (%s OR r.user_id = %s)",
            (rid, g.user["role"] == "staff", g.user["id"]))
        return rows[0] if rows else None

    @app.get("/api/requests/<int:rid>")
    @auth()
    def get_request(rid):
        row = load_request(rid)
        if row is None:  # same answer for "missing" and "not yours"
            return fail(404, "Not found")
        history = database.query(
            "SELECT h.old_status, h.new_status, h.note, h.created_at, u.full_name AS staff_name "
            "FROM request_updates h JOIN users u ON u.id = h.staff_id "
            "WHERE h.request_id = %s ORDER BY h.created_at, h.id", (rid,))
        return jsonify({"request": request_json(row, history=history)})

    @app.patch("/api/requests/<int:rid>/status")
    @auth("staff")
    def update_status(rid):
        data = body()
        new = data.get("status")
        if new not in sec.STATUSES:
            raise sec.ValidationError("status is not valid")
        note = data.get("note", "")
        note = sec.clean_text(note, "note", 0, 500, multiline=True) if note != "" else ""
        current = database.query("SELECT status FROM requests WHERE id = %s", (rid,))
        if not current:
            return fail(404, "Not found")
        old = current[0]["status"]
        if old in sec.TERMINAL:
            return fail(409, f"A {old} request can no longer be changed")
        if old == new:
            return fail(409, "The request already has that status")
        # one statement = one transaction: the change and its history row succeed together
        done = database.query(
            "WITH upd AS (UPDATE requests SET status = %s, updated_at = now() "
            "WHERE id = %s AND status = %s RETURNING id) "
            "INSERT INTO request_updates (request_id, staff_id, old_status, new_status, note) "
            "SELECT id, %s, %s, %s, %s FROM upd RETURNING id",
            (new, rid, old, g.user["id"], old, new, note))
        if not done:  # someone else changed it between our read and our write
            return fail(409, "The request was changed by someone else, reload and try again")
        row = load_request(rid)
        return jsonify({"request": request_json(row)})

    @app.get("/api/stats")
    @auth("staff")
    def stats():
        rows = database.query("SELECT status, count(*)::int AS n FROM requests GROUP BY status")
        counts = {s: 0 for s in sec.STATUSES}
        counts.update({r["status"]: r["n"] for r in rows})
        return jsonify({"counts": counts, "total": sum(counts.values())})

    @app.get("/api/categories")
    def categories():
        return jsonify({"categories": sec.CATEGORIES, "statuses": sec.STATUSES})

    return app


def build():
    logging.basicConfig(level=logging.INFO)
    return create_app()


# gunicorn app:app  -> needs the environment variables described in README.md
app = build() if os.environ.get("JWT_SECRET") else None
