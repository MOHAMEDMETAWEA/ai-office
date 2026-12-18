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


class PostgresTenants:
    """One schema per company in the application's Postgres database.

    The company's data is every table in its schema, and moving between companies is a search_path instead of a
    different file, which is why the app above this line still talks about paths and never about schemas."""

    backend = "postgres"

    def schema(self, tenant_id):
        if not tenant_id or not all(c.isalnum() or c in "-_" for c in tenant_id):
            raise ValueError("invalid tenant id")
        from . import sql
        return sql.safe_ident("tenant_" + tenant_id.lower().replace("-", "_"))

    def path(self, tenant_id):
        return self.schema(tenant_id)

    def exists(self, tenant_id):
        name = self.schema(tenant_id)
        return bool(db.aq1("SELECT 1 AS ok FROM information_schema.schemata WHERE schema_name=?", (name,)))

    def create(self, tenant_id):
        name = self.schema(tenant_id)
        with db.app_conn() as c:
            c.execute("CREATE SCHEMA IF NOT EXISTS " + name)
        with scoped(tenant_id, None):   # build this company's tables, not whichever company the caller is in
            db.init()
        return name

    def delete(self, tenant_id):
        name = self.schema(tenant_id)
        with db.app_conn() as c:
            c.execute("DROP SCHEMA IF EXISTS " + name + " CASCADE")

    def list(self):
        rows = db.aq("SELECT schema_name FROM information_schema.schemata")
        prefix = "tenant_"
        return sorted(r["schema_name"][len(prefix):] for r in rows if r["schema_name"].startswith(prefix))


BACKENDS = {"sqlite": SQLiteTenants, "postgres": PostgresTenants}


def store():
    """The configured tenant store. One call site, so switching backends is one line of config.

    "auto" (the default) follows the database: a Postgres deployment keeps companies in schemas, and a private
    install with no connection string keeps one SQLite file per company, exactly as before."""
    name = getattr(config, "TENANT_BACKEND", "auto")
    if name == "auto":
        from . import sql
        name = "postgres" if sql.backend() == "postgres" else "sqlite"
    try:
        return BACKENDS[name]()
    except KeyError:
        raise ValueError(f"unknown tenant backend '{name}'; known: {sorted(BACKENDS)}")


def pg_schema(tenant_id):
    """The schema a company's tables live in, or None when the store is SQLite or no company is active."""
    if not tenant_id: return None
    try:
        s = store()
    except ValueError:
        return None
    return s.schema(tenant_id) if getattr(s, "backend", "") == "postgres" else None


# --- who is asking, and which company the request is for ----------------------
import contextlib, contextvars, json, secrets, sqlite3, time

from . import db

ROLES = ("owner", "admin", "member")
# A workspace's plan decides how much work it may start in a day. "free" is the hosted plan: one goal a day,
# enforced where goals are created. "paid" is a workspace an operator has switched on by hand after the
# customer paid, which is the honest state of this product until there is a payment route.
PLANS = ("free", "paid")
FREE_PLAN = "free"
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


_MIGRATED = set()

def ensure_tenant(tenant_id, seed_fn=None):
    """Create a company's database (and seed its office) if it is not there yet, and run its migrations once per
    process. Seeding only on creation meant a deployed fix never reached an office that already existed."""
    s = store()
    created = not s.exists(tenant_id)
    if created:
        s.create(tenant_id)
    if seed_fn and (created or tenant_id not in _MIGRATED):
        with scoped(tenant_id, None):
            seed_fn()
        _MIGRATED.add(tenant_id)
    return s.path(tenant_id)


def _repair(tid):
    """Run an existing company's migrations the first time this process touches it."""
    if not tid or tid in _MIGRATED: return
    try:
        from . import seed
        ensure_tenant(tid, seed.seed)
    except Exception:
        pass          # a migration must never be the reason a request fails


def _resolve(user_id=None, requested=None):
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


def resolve(user_id=None, requested=None):
    """Which company a request is for, repaired once per process before it is used."""
    tid = _resolve(user_id, requested)
    _repair(tid)
    return tid


GUEST_PREFIX = "guest-"        # a visitor's own copy of the demo office, and the only ids purge may delete
GUEST_HOURS = 6

def is_guest(tid):
    return bool(tid) and str(tid).startswith(GUEST_PREFIX)


def new_guest():
    """A visitor's own office, built from the same seed a real one gets.

    Data only: no model call, so a visitor who looks and leaves costs a few rows and nothing else. Their work
    lands here and never on the demo office everyone sees, which is the whole reason the copy exists."""
    tid = GUEST_PREFIX + secrets.token_hex(8)
    store().create(tid)
    from . import seed
    with scoped(tid, None):
        seed.seed()
        db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        db.meta_put("guest_created_at", str(int(time.time())))
    clone_showcase(tid)          # the board they see in the first second, before they run anything
    _MIGRATED.add(tid)
    return tid


_SEEN = {}

def touch_guest(tid):
    """Mark a visitor's office as in use right now. Written at most once a minute per copy: the purge needs
    evidence of use, not a timestamp on every request."""
    if not tid or not is_guest(tid): return
    now = time.time()
    if now - _SEEN.get(tid, 0) < 60: return
    _SEEN[tid] = now
    try:
        with scoped(tid, None):
            db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
            db.meta_put("guest_seen_at", str(int(now)))
    except Exception:
        pass

def purge_guests(max_age_hours=None):
    """Delete visitor offices only. The prefix is the entire condition, so the demo office and every real
    company are unreachable from here even if the age check is wrong."""
    hours = GUEST_HOURS if max_age_hours is None else max_age_hours
    cutoff = time.time() - hours * 3600
    s, killed = store(), []
    for tid in s.list():
        if not is_guest(tid): continue
        try:
            with scoped(tid, None):
                seen = db.q1("SELECT v FROM meta WHERE k='guest_seen_at'")
                row = db.q1("SELECT v FROM meta WHERE k='guest_created_at'")
            born = int((seen or row or {}).get("v") or 0)      # last use wins: a copy in use is never "old"
        except Exception:
            born = 0
        if not born: continue          # no record of when it was made: never guess, and never delete work in flight
        if born > cutoff: continue
        if born > time.time() - 3600: continue   # a copy in its first hour may still be someone's open office
        try:
            s.delete(tid); killed.append(tid)
        except Exception:
            pass
    return killed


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
        return db.app_conn(self.path)

    def _x(self, c, query, args=()):
        """Every statement here goes through the dialect: `?` is SQLite's spelling, and Postgres wants `%s`."""
        from . import sql
        return c.execute(sql.adapt(query), args)

    def _init(self):
        from . import sql
        with self._conn() as c:
            for stmt in sql.statements("""
            CREATE TABLE IF NOT EXISTS memberships(user_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
              role TEXT NOT NULL, created_at REAL, PRIMARY KEY(user_id, tenant_id));
            CREATE TABLE IF NOT EXISTS plans(tenant_id TEXT PRIMARY KEY, plan TEXT NOT NULL, set_at REAL);
            """): self._x(c, stmt)

    def add(self, user_id, tenant_id, role="member"):
        if role not in ROLES:
            raise ValueError(f"unknown role '{role}'; known: {list(ROLES)}")
        with self._conn() as c:
            self._x(c, "INSERT INTO memberships(user_id,tenant_id,role,created_at) VALUES(?,?,?,?) "
                      "ON CONFLICT(user_id,tenant_id) DO UPDATE SET role=excluded.role",
                      (user_id, tenant_id, role, time.time()))
        return {"user_id": user_id, "tenant_id": tenant_id, "role": role}

    def role(self, user_id, tenant_id):
        if not user_id or not tenant_id:
            return None
        with self._conn() as c:
            r = self._x(c, "SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (user_id, tenant_id)).fetchone()
        return r["role"] if r else None

    def tenants(self, user_id):
        if not user_id:
            return []
        with self._conn() as c:
            rows = self._x(c, "SELECT tenant_id, role FROM memberships WHERE user_id=? ORDER BY created_at", (user_id,)).fetchall()
        return [dict(r) for r in rows]

    def members(self, tenant_id):
        with self._conn() as c:
            rows = self._x(c, "SELECT user_id, role FROM memberships WHERE tenant_id=? ORDER BY created_at", (tenant_id,)).fetchall()
        return [dict(r) for r in rows]

    def remove(self, user_id, tenant_id):
        with self._conn() as c:
            self._x(c, "DELETE FROM memberships WHERE user_id=? AND tenant_id=?", (user_id, tenant_id))

    def plan(self, tenant_id):
        """The workspace's plan. No row means the hosted free plan, so a workspace cannot be unlimited by accident."""
        if not tenant_id:
            return FREE_PLAN
        with self._conn() as c:
            r = self._x(c, "SELECT plan FROM plans WHERE tenant_id=?", (tenant_id,)).fetchone()
        return (r["plan"] if r else FREE_PLAN) or FREE_PLAN

    def set_plan(self, tenant_id, plan):
        """Switch one workspace on. Called by the operator endpoint, never by the customer's own session."""
        if plan not in PLANS:
            raise ValueError(f"unknown plan '{plan}'; known: {list(PLANS)}")
        with self._conn() as c:
            self._x(c, "INSERT INTO plans(tenant_id,plan,set_at) VALUES(?,?,?) "
                      "ON CONFLICT(tenant_id) DO UPDATE SET plan=excluded.plan, set_at=excluded.set_at",
                      (tenant_id, plan, time.time()))
        return {"tenant_id": tenant_id, "plan": plan}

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
            self._x(c, """CREATE TABLE IF NOT EXISTS invites(token TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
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
            self._x(c, "INSERT INTO invites(token,tenant_id,email,role,created_by,created_at,expires_at) VALUES(?,?,?,?,?,?,?)",
                      (tok, tenant_id, (email or "").strip().lower(), role, created_by, now, now + days * 86400))
        return {"token": tok, "tenant_id": tenant_id, "role": role, "expires_at": now + days * 86400}

    def invite_info(self, token):
        self._invites()
        with self._conn() as c:
            r = self._x(c, "SELECT * FROM invites WHERE token=?", (token,)).fetchone()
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
            self._x(c, "UPDATE invites SET used_by=? WHERE token=?", (user_id, token))
        return {"tenant_id": info["tenant_id"], "role": info["role"]}

    def delete_tenant(self, tenant_id):
        """A deleted company is gone: its memberships, and its file with every row in it."""
        if tenant_id == DEMO_TENANT:
            raise ValueError("the demo workspace cannot be deleted")
        with self._conn() as c:
            self._x(c, "DELETE FROM memberships WHERE tenant_id=?", (tenant_id,))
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
        db.meta_put(k, str(v))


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
        # The showcase board is the demo, not somebody's work: a reset that left the office empty would take
        # away the only thing a visitor came to see. Rewrite it after the clear.
        db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        db.x("DELETE FROM meta WHERE k='showcase_seeded'")
        try:
            from . import seed
            seed.seed_showcase()
        except Exception:
            pass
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
        db.meta_put("company_name", name)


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


SHOWCASE_TABLES = [
    ("employees", ["id", "name", "role", "job_description", "tools", "skills", "model"]),
    ("goals", ["id", "text", "status", "report", "created_at"]),
    ("tasks", ["id", "goal_id", "title", "description", "owner_id", "creator_id", "status", "output",
               "created_at", "updated_at", "artefact", "artefact_kind", "artefact_label"]),
    ("task_versions", ["id", "task_id", "output", "ts"]),
    ("evals", ["id", "task_id", "score", "details", "ts"]),
    ("artefact_files", ["task_id", "name", "body", "ctype", "bytes", "created_at"]),
]

def _clone_showcase_pg(dst):
    """The same copy, done inside the database: two statements per table instead of one per row.

    Both offices are schemas in one database, so Postgres can move the rows itself. Measured on Neon, the
    row-by-row copy cost ~29s for a visitor's first page; this is a dozen round trips instead of hundreds."""
    s_src, s_dst = pg_schema(DEMO_TENANT), pg_schema(dst)
    if not s_src or not s_dst: return False
    with db.app_conn() as c:
        for table, cols in SHOWCASE_TABLES:
            collist = ", ".join(cols)
            try:
                c.execute('DELETE FROM "' + s_dst + '"."' + table + '"')
                c.execute('INSERT INTO "' + s_dst + '"."' + table + '" (' + collist + ')'
                          ' SELECT ' + collist + ' FROM "' + s_src + '"."' + table + '"')
            except Exception:
                continue
    return True

_CLONE_ERRORS = []          # what the last copy failed to write, so "empty office" is never the only evidence


def clone_showcase(dst):
    """A visitor's office starts as a copy of the demo office, not an empty room.

    The board they see in the first second is the evidence the product sells, so it has to be there before
    they run anything. Rows keep their ids, which is what makes owner_id still point at the right employee."""
    from . import sql
    try:
        from . import seed
        with scoped(DEMO_TENANT, None):
            if not db.list_employees(): seed.seed_showcase()
    except Exception:
        pass
    if sql.backend() == "postgres":
        try:
            if _clone_showcase_pg(dst): return True
        except Exception:
            pass
    rows = {}
    with scoped(DEMO_TENANT, None):
        try:
            from . import seed
            if not db.list_employees(): seed.seed_showcase()   # the showcase is what every copy starts from
        except Exception:
            pass
        for table, cols in SHOWCASE_TABLES:
            try: rows[table] = db.q("SELECT " + ", ".join(cols) + " FROM " + table)
            except Exception: rows[table] = []
    with scoped(dst, None):
        for table, cols in SHOWCASE_TABLES:
            if not rows.get(table): continue
            try: db.x("DELETE FROM " + table)
            except Exception: pass
            keys = ["id"] if "id" in cols else ["task_id", "name"]
            for r in rows[table]:
                # A column that holds a list (a role's tools, a task's skills) cannot be bound as a Python list:
                # sqlite refuses it, the row was skipped by a bare except, and the copy lost the whole team while
                # the table had already been emptied. Values are serialised here, and a failure is counted rather
                # than swallowed, so a copy that loses rows says so instead of looking like an empty office.
                def _bind(v):
                    return v if isinstance(v, (str, int, float, bytes, type(None))) else json.dumps(v, ensure_ascii=False)
                try:
                    db.x(sql.upsert(table, cols, keys), tuple(_bind(r[c]) for c in cols))
                except Exception as e:
                    _CLONE_ERRORS.append(f"{table}: {type(e).__name__}: {e}")
    # A copy that lost its team is an empty room, and the demo is what sells the product: a visitor opened it and
    # found zero employees. The clone is a convenience; the office is not, so the office is what gets checked. The
    # insert above still swallows its own error - this is the guard, not the cure.
    try:
        from . import seed as _seed
        with scoped(dst, None):
            if not db.list_employees():
                _seed.seed()
    except Exception:
        pass
    return True

