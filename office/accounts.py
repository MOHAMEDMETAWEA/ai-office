"""Accounts: identity, sessions and recovery, with no third-party provider and no paid service.

Deliberately small: scrypt password hashing from the standard library, opaque session tokens stored
server-side, and single-use recovery codes because there is no email sender yet. Nothing here knows
about offices; tenancy is a separate module so this one can be tested on its own.
"""
import hashlib, hmac, json, os, re, secrets, time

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


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw TEXT NOT NULL,
  name TEXT, created_at REAL, recovery TEXT);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id TEXT NOT NULL, created_at REAL,
  expires_at REAL, revoked INTEGER DEFAULT 0);
"""


class Accounts:
    """users, sessions and recovery codes. One row per person, independent of any office.

    Storage goes through the application connection in db.py, so a private install keeps its SQLite file and a
    hosted one keeps the same rows in Postgres. Nothing here knows which, and nothing here is a company's data."""

    def __init__(self, path):
        self.path = path
        self._init()

    def _conn(self):
        from . import db
        return db.app_conn(self.path)

    def _init(self):
        from . import db, sql
        with self._conn() as c:
            for stmt in sql.statements(SCHEMA): c.execute(stmt)

    # --- users -----------------------------------------------------------------
    def create_user(self, email, password, name=""):
        """Returns (user, recovery_code). The code is shown once: there is no email reset yet."""
        from . import sql
        problem = email_problem(email) or password_problem(password)
        if problem: raise ValueError(problem)
        email = email.strip().lower()
        uid, code = "usr_" + secrets.token_hex(8), secrets.token_urlsafe(10)
        try:
            with self._conn() as c:
                c.execute(sql.adapt("INSERT INTO users(id,email,pw,name,created_at,recovery) VALUES(?,?,?,?,?,?)"),
                          (uid, email, _hash(password), (name or "").strip()[:60], time.time(), _hash(code)))
        except Exception as e:
            if sql.is_duplicate(e): raise ValueError("an account with that email already exists")
            raise
        return self.get_user(uid), code

    def get_user(self, uid):
        from . import sql
        with self._conn() as c:
            r = c.execute(sql.adapt("SELECT id,email,name,created_at FROM users WHERE id=?"), (uid,)).fetchone()
        return dict(r) if r else None

    def authenticate(self, email, password):
        """Returns the user, or None. Same answer for an unknown email and a wrong password."""
        from . import sql
        with self._conn() as c:
            r = c.execute(sql.adapt("SELECT * FROM users WHERE email=?"), ((email or "").strip().lower(),)).fetchone()
        if not r or not verify_password(password or "", r["pw"]): return None
        return {"id": r["id"], "email": r["email"], "name": r["name"]}

    def change_password(self, user_id, current, new, keep_token=None):
        """Change your own password. Every other session of that account is revoked, and the session that made
        the change keeps working: a password change should not throw the person out of the tab they are in."""
        from . import sql
        problem = password_problem(new)
        if problem: raise ValueError(problem)
        with self._conn() as c:
            r = c.execute(sql.adapt("SELECT pw FROM users WHERE id=?"), (user_id,)).fetchone()
            if not r or not verify_password(current or "", r["pw"]):
                raise ValueError("that is not your current password")
            if verify_password(new, r["pw"]):
                raise ValueError("the new password is the same as the old one")
            c.execute(sql.adapt("UPDATE users SET pw=? WHERE id=?"), (_hash(new), user_id))
            c.execute(sql.adapt("UPDATE sessions SET revoked=1 WHERE user_id=? AND token<>?"), (user_id, keep_token or ""))
        return True

    def use_recovery_code(self, email, code, new_password):
        """Single-use: a correct code sets a new password and burns the code."""
        from . import sql
        problem = password_problem(new_password)
        if problem: raise ValueError(problem)
        with self._conn() as c:
            r = c.execute(sql.adapt("SELECT id,recovery FROM users WHERE email=?"), ((email or "").strip().lower(),)).fetchone()
            if not r or not verify_password(code or "", r["recovery"]): raise ValueError("that recovery code is not valid")
            fresh = secrets.token_urlsafe(10)
            c.execute(sql.adapt("UPDATE users SET pw=?, recovery=? WHERE id=?"), (_hash(new_password), _hash(fresh), r["id"]))
            c.execute(sql.adapt("UPDATE sessions SET revoked=1 WHERE user_id=?"), (r["id"],))
        return fresh

    def admin_new_recovery(self, email):
        """Mint a fresh one-time recovery code for an account, for the operator when there is no email sender.

        The operator reads the code to the customer, and the customer sets their own password with it, so nobody
        at the desk ever chooses a customer's password. Only the hash is stored, and the code is replaced the
        moment it is used."""
        from . import sql
        email = (email or "").strip().lower()
        code = secrets.token_urlsafe(10)
        with self._conn() as c:
            r = c.execute(sql.adapt("SELECT id FROM users WHERE email=?"), (email,)).fetchone()
            if not r: raise ValueError("no account with that email")
            c.execute(sql.adapt("UPDATE users SET recovery=? WHERE id=?"), (_hash(code), r["id"]))
        return code

    def find(self, email):
        """The account row for an email, or None. The operator path needs the id without a password."""
        from . import sql
        with self._conn() as c:
            r = c.execute(sql.adapt("SELECT id,email,name,created_at FROM users WHERE email=?"),
                          ((email or "").strip().lower(),)).fetchone()
        return dict(r) if r else None

    def delete_user(self, user_id):
        """Close an account for good: the person's row and every session of theirs. Workspaces are the caller's
        business, because tenancy owns those files and has to remove them first."""
        from . import sql
        with self._conn() as c:
            c.execute(sql.adapt("DELETE FROM sessions WHERE user_id=?"), (user_id,))
            c.execute(sql.adapt("DELETE FROM users WHERE id=?"), (user_id,))
        return True

    # --- sessions --------------------------------------------------------------
    def new_session(self, user_id, days=SESSION_DAYS):
        from . import sql
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._conn() as c:
            c.execute(sql.adapt("INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)"),
                      (token, user_id, now, now + days * 86400))
        return token

    def session_user(self, token):
        from . import sql
        if not token: return None
        with self._conn() as c:
            r = c.execute(sql.adapt("SELECT user_id,expires_at,revoked FROM sessions WHERE token=?"), (token,)).fetchone()
        if not r or r["revoked"] or r["expires_at"] < time.time(): return None
        return self.get_user(r["user_id"])

    def revoke(self, token):
        from . import sql
        with self._conn() as c:
            c.execute(sql.adapt("UPDATE sessions SET revoked=1 WHERE token=?"), (token,))

    def revoke_all(self, user_id):
        from . import sql
        with self._conn() as c:
            c.execute(sql.adapt("UPDATE sessions SET revoked=1 WHERE user_id=?"), (user_id,))
