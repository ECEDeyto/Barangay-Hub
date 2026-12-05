"""Test-only PostgreSQL connection built on libpq (ctypes).

The production code uses psycopg 3, which could not be installed in the test
sandbox. This shim talks to the same real PostgreSQL server through libpq with
true bound parameters (PQexecParams), and offers the tiny subset of the psycopg
interface that db.py uses: connect(), conn.execute(sql, params), cur.fetchall().
"""
import ctypes, ctypes.util, datetime, decimal, json, re

_lib = ctypes.CDLL(ctypes.util.find_library("pq") or "libpq.so.5")
_lib.PQconnectdb.restype = ctypes.c_void_p
_lib.PQstatus.argtypes = [ctypes.c_void_p]
_lib.PQerrorMessage.restype = ctypes.c_char_p
_lib.PQerrorMessage.argtypes = [ctypes.c_void_p]
_lib.PQfinish.argtypes = [ctypes.c_void_p]
_lib.PQexec.restype = ctypes.c_void_p
_lib.PQexec.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
_lib.PQexecParams.restype = ctypes.c_void_p
_lib.PQexecParams.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p,
                              ctypes.POINTER(ctypes.c_char_p), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
_lib.PQresultStatus.argtypes = [ctypes.c_void_p]
_lib.PQresultErrorMessage.restype = ctypes.c_char_p
_lib.PQresultErrorMessage.argtypes = [ctypes.c_void_p]
_lib.PQnfields.argtypes = [ctypes.c_void_p]
_lib.PQfname.restype = ctypes.c_char_p
_lib.PQfname.argtypes = [ctypes.c_void_p, ctypes.c_int]
_lib.PQftype.restype = ctypes.c_uint
_lib.PQftype.argtypes = [ctypes.c_void_p, ctypes.c_int]
_lib.PQgetvalue.restype = ctypes.c_char_p
_lib.PQgetvalue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
_lib.PQgetisnull.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
_lib.PQclear.argtypes = [ctypes.c_void_p]
_lib.PQntuples.argtypes = [ctypes.c_void_p]

COMMAND_OK, TUPLES_OK = 1, 2
INT_OIDS = {20, 21, 23}


def _convert(oid, text):
    if oid in INT_OIDS: return int(text)
    if oid == 16: return text == "t"
    if oid in (114, 3802): return json.loads(text)
    if oid == 1700: return decimal.Decimal(text)
    if oid == 1184: return datetime.datetime.fromisoformat(text)
    return text


class _Cursor:
    def __init__(self, description, rows): self.description, self._rows = description, rows
    def fetchall(self): return self._rows


class PgError(Exception):
    pass


class Connection:
    def __init__(self, dsn):
        self.h = _lib.PQconnectdb(dsn.encode())
        if _lib.PQstatus(self.h) != 0:
            msg = _lib.PQerrorMessage(self.h).decode(errors="replace")
            _lib.PQfinish(self.h)
            raise PgError("connection failed: " + msg)

    def __enter__(self): return self
    def __exit__(self, *exc):
        _lib.PQfinish(self.h)
        return False

    def execute(self, sql, params=()):
        _lib.PQclear(_lib.PQexec(self.h, b"SET client_min_messages = warning"))
        _lib.PQclear(_lib.PQexec(self.h, b"BEGIN"))
        sql = sql.replace("%%", "\0")
        n = 0
        def number(_m):
            nonlocal n
            n += 1
            return f"${n}"
        sql = re.sub(r"%s", number, sql).replace("\0", "%")
        if n != len(params):
            raise PgError(f"{n} placeholders but {len(params)} values")
        arr = (ctypes.c_char_p * max(n, 1))()
        for i, p in enumerate(params):
            if p is None: arr[i] = None
            elif isinstance(p, bool): arr[i] = b"true" if p else b"false"
            else: arr[i] = str(p).encode()
        res = _lib.PQexecParams(self.h, sql.encode(), n, None, arr if n else None, None, None, 0)
        status = _lib.PQresultStatus(res)
        if status not in (COMMAND_OK, TUPLES_OK):
            msg = _lib.PQresultErrorMessage(res).decode(errors="replace")
            _lib.PQclear(res)
            _lib.PQclear(_lib.PQexec(self.h, b"ROLLBACK"))
            raise PgError(msg.strip())
        rows, description = [], None
        if status == TUPLES_OK:
            cols = [(_lib.PQfname(res, c).decode(), _lib.PQftype(res, c)) for c in range(_lib.PQnfields(res))]
            description = [c[0] for c in cols]
            for r in range(_lib.PQntuples(res)):
                rows.append({name: (None if _lib.PQgetisnull(res, r, c) else
                                    _convert(oid, _lib.PQgetvalue(res, r, c).decode()))
                             for c, (name, oid) in enumerate(cols)})
        _lib.PQclear(res)
        _lib.PQclear(_lib.PQexec(self.h, b"COMMIT"))
        return _Cursor(description, rows)
