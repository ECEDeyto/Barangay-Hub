"""Data access layer: one thin wrapper around PostgreSQL.

Production uses psycopg 3 (see requirements.txt). The constructor accepts any
`connect` callable that returns a DB-API style connection, which is how the
automated tests plug in a libpq-based connection to a real PostgreSQL server.
SQL uses %s placeholders only: values never get concatenated into SQL text.
"""

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id            SERIAL PRIMARY KEY,
        email         TEXT NOT NULL UNIQUE,
        full_name     TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        role          TEXT NOT NULL CHECK (role IN ('citizen','staff')),
        created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    """CREATE TABLE IF NOT EXISTS requests (
        id            SERIAL PRIMARY KEY,
        user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        category      TEXT NOT NULL,
        title         TEXT NOT NULL,
        description   TEXT NOT NULL,
        location_text TEXT NOT NULL,
        status        TEXT NOT NULL DEFAULT 'submitted'
                      CHECK (status IN ('submitted','in_review','in_progress','resolved','rejected')),
        weather       JSONB,
        created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    """CREATE TABLE IF NOT EXISTS request_updates (
        id          SERIAL PRIMARY KEY,
        request_id  INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
        staff_id    INTEGER NOT NULL REFERENCES users(id),
        old_status  TEXT NOT NULL,
        new_status  TEXT NOT NULL,
        note        TEXT NOT NULL DEFAULT '',
        created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX IF NOT EXISTS idx_requests_user ON requests(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_requests_status ON requests(status)",
    "CREATE INDEX IF NOT EXISTS idx_updates_request ON request_updates(request_id)",
]


class DatabaseError(Exception):
    """Raised when the database cannot be reached or a query fails."""


class Database:
    def __init__(self, url=None, connect=None):
        self.url = url
        self._connect = connect or self._psycopg_connect

    def _psycopg_connect(self):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(self.url, row_factory=dict_row, connect_timeout=20)

    def query(self, sql, params=()):
        """Run one statement in its own transaction and return all rows (list of dicts)."""
        try:
            with self._connect() as conn:
                cur = conn.execute(sql, tuple(params))
                return cur.fetchall() if cur.description else []
        except Exception as exc:  # noqa: BLE001 - one error type for callers
            raise DatabaseError(type(exc).__name__) from exc

    def execute(self, sql, params=()):
        self.query(sql, params)

    def ensure_schema(self):
        for statement in SCHEMA:
            self.execute(statement)
