"""Where a company's data lives, behind one interface.

Today: one SQLite file per tenant under the data directory. Later: a persistent disk or a hosted
database is a different class implementing the same three methods, chosen by configuration, not a
rewrite of the app. Nothing outside this module knows how the bytes are stored.
"""
from pathlib import Path

from . import config


class SQLiteTenants:
    """One file per tenant. Deleting a tenant deletes its file, which is the whole of its data."""

    backend = "sqlite"

    def __init__(self, root=None):
        self.root = Path(root or getattr(config, "TENANTS_DIR", "tenants"))

    def path(self, tenant_id):
        if not tenant_id or not all(c.isalnum() or c in "-_" for c in tenant_id):
            raise ValueError("invalid tenant id")
        self.root.mkdir(parents=True, exist_ok=True)
        return str(self.root / f"{tenant_id}.db")

    def exists(self, tenant_id):
        return Path(self.path(tenant_id)).exists()

    def create(self, tenant_id):
        from . import db
        previous, db_path = config.DB_PATH, self.path(tenant_id)
        try:
            config.DB_PATH = db_path
            with scoped(None, None):   # build this file, not whatever tenant the caller happens to be in
                db.init()
        finally:
            config.DB_PATH = previous
        return db_path

    def delete(self, tenant_id):
        p = Path(self.path(tenant_id))
        for suffix in ("", "-wal", "-shm"):
            f = Path(str(p) + suffix)
            if f.exists(): f.unlink()

    def list(self):
        if not self.root.exists(): return []
        return sorted(p.stem for p in self.root.glob("*.db"))


BACKENDS = {"sqlite": SQLiteTenants}


def store():
    """The configured tenant store. One call site, so switching backends is one line of config."""
    name = getattr(config, "TENANT_BACKEND", "sqlite")
    try:
        return BACKENDS[name]()
    except KeyError:
        raise ValueError(f"unknown tenant backend '{name}'; known: {sorted(BACKENDS)}")


# --- who is asking, and which company the request is for ----------------------
import contextlib, contextvars, secrets, sqlite3, time

from . import db

ROLES = ("owner", "admin", "member")
DEMO_TENANT = "demo"

_active = contextvars.ContextVar("tenant", default=None)
_acting = contextvars.ContextVar("acting_user", default=None)


def active():
    """The company this request is running as, or None in single-tenant mode."""
    return _active.get()


def acting_user():
    """The authenticated user id behind this request, or None for a visitor."""
    return _acting.get()


@contextlib.contextmanager
def scoped(tenant_id=None, user_id=None):
    """Everything inside this block reads and writes that company's data only."""
    t = _active.set(tenant_id)
    u = _acting.set(user_id)
    try:
        yield
    finally:
        _active.reset(t)
        _acting.reset(u)


def db_path():
    """The one place the app decides which company's database a query hits."""
    tid = active()
    if not tid:
        return config.DB_PATH
    s = store()
    if not s.exists(tid):
        raise LookupError(f"unknown workspace '{tid}'")
    return s.path(tid)


def ensure_tenant(tenant_id, seed_fn=None):
    """Create a company's database (and seed its office) if it is not there yet."""
    s = store()
    if not s.exists(tenant_id):
        s.create(tenant_id)
        if seed_fn:
            with scoped(tenant_id, None):
                seed_fn()
    return s.path(tenant_id)


def resolve(user_id=None, requested=None):
    """Which company a request is for. Raises PermissionError when it asks for one it may not have."""
    if not config.ACCOUNTS:
        return None
    requested = (requested or "").strip() or None
    if not user_id:
        if requested and requested != DEMO_TENANT:
            raise PermissionError("sign in to reach that workspace")
        return DEMO_TENANT
    m = Memberships()
    mine = {t["tenant_id"]: t["role"] for t in m.tenants(user_id)}
    if requested:
        if requested not in mine:
            raise PermissionError("you are not a member of that workspace")
        return requested
    if mine:
        return sorted(mine)[0]
    return None


def name_for(user_id):
    """A user's display name, looked up from the accounts table at display time, never typed in."""
    if not user_id:
        return ""
    from .accounts import Accounts
    u = Accounts(config.ACCOUNTS_DB).get_user(user_id)
    return (u or {}).get("name") or (u or {}).get("email") or ""


class Memberships:
    """Who belongs to which company, and with what role. Lives with the accounts, not with an office."""

    def __init__(self, path=None):
        self.path = path or config.ACCOUNTS_DB
        self._init()

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    def _init(self):
        with self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS memberships(user_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
              role TEXT NOT NULL, created_at REAL, PRIMARY KEY(user_id, tenant_id));
            """)

    def add(self, user_id, tenant_id, role="member"):
        if role not in ROLES:
            raise ValueError(f"unknown role '{role}'; known: {list(ROLES)}")
        with self._conn() as c:
            c.execute("INSERT INTO memberships(user_id,tenant_id,role,created_at) VALUES(?,?,?,?) "
                      "ON CONFLICT(user_id,tenant_id) DO UPDATE SET role=excluded.role",
                      (user_id, tenant_id, role, time.time()))
        return {"user_id": user_id, "tenant_id": tenant_id, "role": role}

    def role(self, user_id, tenant_id):
        if not user_id or not tenant_id:
            return None
        with self._conn() as c:
            r = c.execute("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (user_id, tenant_id)).fetchone()
        return r["role"] if r else None

    def tenants(self, user_id):
        if not user_id:
            return []
        with self._conn() as c:
            rows = c.execute("SELECT tenant_id, role FROM memberships WHERE user_id=? ORDER BY created_at", (user_id,)).fetchall()
        return [dict(r) for r in rows]

    def members(self, tenant_id):
        with self._conn() as c:
            rows = c.execute("SELECT user_id, role FROM memberships WHERE tenant_id=? ORDER BY created_at", (tenant_id,)).fetchall()
        return [dict(r) for r in rows]

    def remove(self, user_id, tenant_id):
        with self._conn() as c:
            c.execute("DELETE FROM memberships WHERE user_id=? AND tenant_id=?", (user_id, tenant_id))

    def can_approve(self, user_id, tenant_id, requester_user_id=None):
        """Owner and admin approve anything. A member only their own request. The open demo approves freely."""
        if not config.ACCOUNTS:
            return True
        if tenant_id == DEMO_TENANT and not user_id:
            return True
        role = self.role(user_id, tenant_id)
        if role in ("owner", "admin"):
            return True
        if role == "member":
            return bool(user_id) and requester_user_id == user_id
        return False

    # --- invites ---------------------------------------------------------------
    def _invites(self):
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS invites(token TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
              email TEXT, role TEXT NOT NULL, created_by TEXT, created_at REAL, expires_at REAL, used_by TEXT)""")

    def invite(self, tenant_id, email, role="member", days=7, created_by=None):
        """An owner or admin can invite. The token is the whole secret: one use, seven days."""
        if role not in ROLES:
            raise ValueError(f"unknown role '{role}'; known: {list(ROLES)}")
        if role == "owner":
            raise ValueError("a company has one owner; invite as admin or member")
        self._invites()
        tok = secrets.token_urlsafe(24)
        now = time.time()
        with self._conn() as c:
            c.execute("INSERT INTO invites(token,tenant_id,email,role,created_by,created_at,expires_at) VALUES(?,?,?,?,?,?,?)",
                      (tok, tenant_id, (email or "").strip().lower(), role, created_by, now, now + days * 86400))
        return {"token": tok, "tenant_id": tenant_id, "role": role, "expires_at": now + days * 86400}

    def invite_info(self, token):
        self._invites()
        with self._conn() as c:
            r = c.execute("SELECT * FROM invites WHERE token=?", (token,)).fetchone()
        if not r: return None
        d = dict(r)
        if d["used_by"]: return None
        if d["expires_at"] < time.time(): return None
        return d

    def accept(self, token, user_id, email=""):
        """Join the company the invite names, with the role it names. One use, then it is spent."""
        info = self.invite_info(token)
        if not info: raise ValueError("that invite is not valid any more")
        if info["email"] and email and info["email"] != (email or "").strip().lower():
            raise ValueError("that invite was sent to a different address")
        self.add(user_id, info["tenant_id"], info["role"])
        with self._conn() as c:
            c.execute("UPDATE invites SET used_by=? WHERE token=?", (user_id, token))
        return {"tenant_id": info["tenant_id"], "role": info["role"]}

    def delete_tenant(self, tenant_id):
        """A deleted company is gone: its memberships, and its file with every row in it."""
        if tenant_id == DEMO_TENANT:
            raise ValueError("the demo workspace cannot be deleted")
        with self._conn() as c:
            c.execute("DELETE FROM memberships WHERE tenant_id=?", (tenant_id,))
        store().delete(tenant_id)


def new_tenant_id():
    return "co_" + secrets.token_hex(6)


def _meta_get(k):
    with scoped(DEMO_TENANT, None):
        db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        r = db.q1("SELECT v FROM meta WHERE k=?", (k,))
    return r["v"] if r else ""


def _meta_set(k, v):
    with scoped(DEMO_TENANT, None):
        db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        db.x("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, str(v)))


def demo_resets_at(hours=None, now=None):
    """When the open demo next clears its work. The page says this out loud, so nobody is surprised."""
    hours = config.DEMO_RESET_HOURS if hours is None else hours
    if not config.ACCOUNTS or hours <= 0:
        return None
    now = time.time() if now is None else now
    last = float(_meta_get("demo_reset") or 0) or now
    return last + hours * 3600


def demo_reset_if_due(hours=None, now=None):
    """Clear the demo's work once its window has passed. Keeps the team, skills and company."""
    hours = config.DEMO_RESET_HOURS if hours is None else hours
    if not config.ACCOUNTS or hours <= 0:
        return False
    now = time.time() if now is None else now
    last = float(_meta_get("demo_reset") or 0)
    if last and now - last < hours * 3600:
        return False
    if not store().exists(DEMO_TENANT):
        return False
    with scoped(DEMO_TENANT, None):
        db.reset_work()
    _meta_set("demo_reset", now)
    return True


def company_name(tenant_id):
    """The name a company goes by. Falls back to the id, so nothing ever shows a blank."""
    if not tenant_id: return ""
    try:
        return _meta_get_for(tenant_id, "company_name") or tenant_id
    except Exception:
        return tenant_id


def set_company_name(tenant_id, name):
    name = (name or "").strip()[:80]
    if not name: return
    with scoped(tenant_id, None):
        db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        db.x("INSERT OR REPLACE INTO meta(k,v) VALUES('company_name',?)", (name,))


def _meta_get_for(tenant_id, key):
    with scoped(tenant_id, None):
        db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        r = db.q1("SELECT v FROM meta WHERE k=?", (key,))
    return r["v"] if r else ""


def ensure_company(user, name=""):
    """A new account gets its own company, seeded, with them as owner. Returns the tenant id."""
    from . import seed
    tid = new_tenant_id()
    ensure_tenant(tid, seed.seed)
    label = (name or "").strip() or (((user or {}).get("name") or "Your") + " workspace")
    set_company_name(tid, label)
    return tid


def workspaces_for(user_id):
    """Every company this person belongs to, with the name to show and the role they hold."""
    out = []
    for m in Memberships().tenants(user_id):
        out.append({"tenant_id": m["tenant_id"], "role": m["role"], "name": company_name(m["tenant_id"])})
    return out
