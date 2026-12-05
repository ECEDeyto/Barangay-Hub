"""Security helpers: password hashing, JWT tokens, rate limiting, validation."""
import base64, hashlib, hmac, os, re, threading, time
from collections import defaultdict, deque

import jwt

# ---- passwords: scrypt with a random per-user salt (stdlib, memory-hard) ----
# OWASP Password Storage Cheat Sheet: N=2^15 (32 MiB), r=8, p=3 is one of its equivalent minimum settings
_N, _R, _P = 2 ** 15, 8, 3
_MAXMEM = 128 * 1024 * 1024


def hash_password(password):
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32, maxmem=_MAXMEM)
    b64 = lambda b: base64.b64encode(b).decode()
    return f"scrypt${_N}${_R}${_P}${b64(salt)}${b64(digest)}"


def verify_password(password, stored):
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt),
                                n=int(n), r=int(r), p=int(p), dklen=len(expected), maxmem=_MAXMEM)
        return hmac.compare_digest(actual, expected)
    except Exception:  # malformed hash -> never authenticate
        return False


# a hash to compare against when the e-mail does not exist (equalises timing)
DUMMY_HASH = hash_password("not-a-real-password-1")


# ---- JWT (HS256) ----
def make_token(secret, user_id, role, ttl_minutes):
    now = int(time.time())
    return jwt.encode({"sub": str(user_id), "role": role, "iat": now,
                       "exp": now + ttl_minutes * 60}, secret, algorithm="HS256")


def read_token(secret, token):
    """Return the payload, or None for any invalid, expired or unsigned token."""
    try:
        return jwt.decode(token, secret, algorithms=["HS256"],
                          options={"require": ["exp", "iat", "sub"]})
    except jwt.PyJWTError:
        return None


# ---- sliding-window rate limiter (in memory, per process) ----
class RateLimiter:
    def __init__(self, limit, window=60):
        self.limit, self.window = limit, window
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True

    def retry_after(self, key):
        with self.lock:
            q = self.hits.get(key)
            return max(1, int(self.window - (time.monotonic() - q[0]))) if q else 1


# ---- input validation ----
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,20}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

CATEGORIES = ["Barangay clearance", "Certificate of indigency", "Street light repair",
              "Garbage collection", "Flooding or drainage", "Noise complaint", "Other"]
STATUSES = ["submitted", "in_review", "in_progress", "resolved", "rejected"]
TERMINAL = {"resolved", "rejected"}


class ValidationError(ValueError):
    pass


def clean_text(value, field, min_len, max_len, multiline=False):
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be text")
    value = value.strip()
    if _CONTROL.search(value) or (not multiline and ("\n" in value or "\r" in value)):
        raise ValidationError(f"{field} contains invalid characters")
    if not (min_len <= len(value) <= max_len):
        raise ValidationError(f"{field} must be {min_len}-{max_len} characters")
    return value


def clean_email(value):
    value = clean_text(value, "email", 5, 254).lower()
    if not _EMAIL.match(value):
        raise ValidationError("email is not valid")
    return value


# NIST SP 800-63B-4: length is what counts (15+ for a single-factor password), no composition
# rules, and a check against commonly used passwords.
MIN_PASSWORD = 15
_COMMON = {"passwordpassword", "password1234567", "123456789012345", "1234567890123456",
           "qwertyuiopasdfgh", "iloveyouiloveyou", "barangaybarangay", "letmeinletmein1"}


def clean_password(value, email="", name=""):
    if not isinstance(value, str) or not (MIN_PASSWORD <= len(value) <= 128):
        raise ValidationError(f"password must be {MIN_PASSWORD}-128 characters (a short passphrase works well)")
    low = value.lower()
    local = email.split("@")[0].lower()
    if low in _COMMON or len(set(low)) < 5 or (len(local) >= 4 and local in low):
        raise ValidationError("that password is too easy to guess, choose another")
    return value
