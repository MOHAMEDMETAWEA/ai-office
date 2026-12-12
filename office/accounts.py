"""Accounts: identity, sessions and recovery, with no third-party provider and no paid service.

Deliberately small: scrypt password hashing from the standard library, opaque session tokens stored
server-side, and single-use recovery codes because there is no email sender yet. Nothing here knows
about offices; tenancy is a separate module so this one can be tested on its own.
"""
import hashlib, hmac, json, os, re, secrets, sqlite3, time

SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
MIN_PASSWORD = 10
SESSION_DAYS = 14


def _hash(password, salt=None):
    salt = salt or os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT["n"], r=SCRYPT["r"], p=SCRYPT["p"], dklen=32)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${dk.hex()}"


def verify_password(password, stored):
    """Constant-time check against a stored scrypt hash. Never raises on a malformed row."""
    try:
        algo, n, r, p, salt, digest = (stored or "").split("$")
        if algo != "scrypt": return False
        dk = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(dk.hex(), digest)
    except (ValueError, AttributeError):
        return False


def password_problem(password):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        return f"password must be at least {MIN_PASSWORD} characters"
    if password.lower() in ("password12", "12345678910"):
        return "that password is too common"
    return None


def email_problem(email):
    if not isinstance(email, str) or not EMAIL_RE.match(email.strip()):
        return "that does not look like an email address"
    return None


class Accounts:
    """users, sessions and recovery codes. One row per person, independent of any office."""

    def __init__(self, path):
        self.path = path
        self._init()

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    def _init(self):
        with self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw TEXT NOT NULL,
              name TEXT, created_at REAL, recovery TEXT);
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id TEXT NOT NULL, created_at REAL,
              expires_at REAL, revoked INTEGER DEFAULT 0);
            """)

    # --- users -----------------------------------------------------------------
    def create_user(self, email, password, name=""):
        """Returns (user, recovery_code). The code is shown once: there is no email reset yet."""
        problem = email_problem(email) or password_problem(password)
        if problem: raise ValueError(problem)
        email = email.strip().lower()
        uid, code = "usr_" + secrets.token_hex(8), secrets.token_urlsafe(10)
        try:
            with self._conn() as c:
                c.execute("INSERT INTO users(id,email,pw,name,created_at,recovery) VALUES(?,?,?,?,?,?)",
                          (uid, email, _hash(password), (name or "").strip()[:60], time.time(), _hash(code)))
        except sqlite3.IntegrityError:
            raise ValueError("an account with that email already exists")
        return self.get_user(uid), code

    def get_user(self, uid):
        with self._conn() as c:
            r = c.execute("SELECT id,email,name,created_at FROM users WHERE id=?", (uid,)).fetchone()
        return dict(r) if r else None

    def authenticate(self, email, password):
        """Returns the user, or None. Same answer for an unknown email and a wrong password."""
        with self._conn() as c:
            r = c.execute("SELECT * FROM users WHERE email=?", ((email or "").strip().lower(),)).fetchone()
        if not r or not verify_password(password or "", r["pw"]): return None
        return {"id": r["id"], "email": r["email"], "name": r["name"]}

    def change_password(self, user_id, current, new, keep_token=None):
        """Change your own password. Every other session of that account is revoked, and the session that made
        the change keeps working: a password change should not throw the person out of the tab they are in."""
        problem = password_problem(new)
        if problem: raise ValueError(problem)
        with self._conn() as c:
            r = c.execute("SELECT pw FROM users WHERE id=?", (user_id,)).fetchone()
            if not r or not verify_password(current or "", r["pw"]):
                raise ValueError("that is not your current password")
            if verify_password(new, r["pw"]):
                raise ValueError("the new password is the same as the old one")
            c.execute("UPDATE users SET pw=? WHERE id=?", (_hash(new), user_id))
            c.execute("UPDATE sessions SET revoked=1 WHERE user_id=? AND token<>?", (user_id, keep_token or ""))
        return True

    def use_recovery_code(self, email, code, new_password):
        """Single-use: a correct code sets a new password and burns the code."""
        problem = password_problem(new_password)
        if problem: raise ValueError(problem)
        with self._conn() as c:
            r = c.execute("SELECT id,recovery FROM users WHERE email=?", ((email or "").strip().lower(),)).fetchone()
            if not r or not verify_password(code or "", r["recovery"]): raise ValueError("that recovery code is not valid")
            fresh = secrets.token_urlsafe(10)
            c.execute("UPDATE users SET pw=?, recovery=? WHERE id=?", (_hash(new_password), _hash(fresh), r["id"]))
            c.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (r["id"],))
        return fresh

    # --- sessions --------------------------------------------------------------
    def new_session(self, user_id, days=SESSION_DAYS):
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._conn() as c:
            c.execute("INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                      (token, user_id, now, now + days * 86400))
        return token

    def session_user(self, token):
        if not token: return None
        with self._conn() as c:
            r = c.execute("SELECT user_id,expires_at,revoked FROM sessions WHERE token=?", (token,)).fetchone()
        if not r or r["revoked"] or r["expires_at"] < time.time(): return None
        return self.get_user(r["user_id"])

    def revoke(self, token):
        with self._conn() as c:
            c.execute("UPDATE sessions SET revoked=1 WHERE token=?", (token,))

    def revoke_all(self, user_id):
        with self._conn() as c:
            c.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (user_id,))
