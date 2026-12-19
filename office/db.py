import base64, json, os, socket, sqlite3, threading, time, uuid
from contextlib import contextmanager
from . import config, sql, tenancy

SCHEMA = """
CREATE TABLE IF NOT EXISTS employees(id TEXT PRIMARY KEY, name TEXT, role TEXT, job_description TEXT,
  tools TEXT, skills TEXT, model TEXT, status TEXT DEFAULT 'idle');
CREATE TABLE IF NOT EXISTS goals(id TEXT PRIMARY KEY, text TEXT, status TEXT, report TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, goal_id TEXT, title TEXT, description TEXT, owner_id TEXT,
  creator_id TEXT, status TEXT, output TEXT, created_at REAL, updated_at REAL,
  artefact TEXT, artefact_kind TEXT, artefact_label TEXT);
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, employee_id TEXT, task_id TEXT, goal_id TEXT, steps INTEGER,
  input_tokens INTEGER, output_tokens INTEGER, status TEXT, error TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS audit_log(id @PK@, run_id TEXT, employee_id TEXT,
  tool TEXT, args TEXT, result_preview TEXT, ts REAL, goal_id TEXT, task_id TEXT, user_id TEXT);
CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, kind TEXT, summary TEXT, payload TEXT, requested_by TEXT,
  status TEXT, result TEXT, created_at REAL, resolved_at REAL, requested_by_user TEXT);
CREATE TABLE IF NOT EXISTS messages(id @PK@, employee_id TEXT, role TEXT, content TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS notes(id @PK@, employee_id TEXT, text TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS schedules(id TEXT PRIMARY KEY, name TEXT, employee_id TEXT, prompt TEXT,
  interval_s INTEGER, next_run REAL, enabled INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS meetings(id TEXT PRIMARY KEY, topic TEXT, participants TEXT, transcript TEXT,
  summary TEXT, status TEXT, goal_id TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS task_versions(id @PK@, task_id TEXT, output TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS evals(id @PK@, task_id TEXT, score REAL, details TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS artefact_files(task_id TEXT, name TEXT, body TEXT, ctype TEXT, bytes INTEGER,
  created_at REAL, PRIMARY KEY(task_id, name));
"""
JSONF = {"tools", "skills", "payload", "participants", "transcript", "details"}

def _pg_addr(url):
    """Some hosts resolve the database's name to IPv6 first and have no IPv6 route, which reads as
    "connection is bad" and looks like a wrong password. Resolve to IPv4 ourselves and hand libpq the
    address; it still uses the hostname for TLS, so verification is unchanged."""
    from urllib.parse import urlparse
    try:
        host = urlparse(url or "").hostname
        if not host: return {}
        v4 = socket.getaddrinfo(host, 5432, socket.AF_INET)
        return {"hostaddr": v4[0][4][0]} if v4 else {}
    except Exception:
        return {}

# A pool, because a Postgres connection is a network round trip: measured against Neon, opening one and running a
# query costs ~500 ms while the same query on a reused connection costs ~80 ms. An office creation runs dozens of
# queries, so a connection per query turned a two-second signup into minutes.
_POOL = []
_POOL_LOCK = threading.Lock()
POOL_MAX = 12
# Created at import, not lazily: two threads racing the lazy version could each build their own semaphore and
# release into a different one, which leaks slots until every query blocks forever.
_POOL_SLOTS = threading.Semaphore(POOL_MAX)
CONNECT_TIMEOUT = int(os.getenv("PG_CONNECT_TIMEOUT", "10"))

def _slot():
    return _POOL_SLOTS

@contextmanager
def _postgres(schema=None):
    """A Postgres connection from the pool, opened only when a connection string is configured, so a SQLite
    deployment never needs the driver installed. Rows come back as dicts, which is what the rest of db.py expects.

    `schema` is the company whose data this connection may touch, as a search_path, which is the Postgres
    spelling of "this file". None means the application's own tables, which always live in public."""
    import psycopg                                  # imported here on purpose: not a dependency of the SQLite path
    from psycopg.rows import dict_row
    slot = _slot()
    slot.acquire()
    c = None
    try:
        with _POOL_LOCK:
            if _POOL: c = _POOL.pop()
        if c is None or getattr(c, "closed", False) or getattr(c, "broken", False):
            try:
                c = psycopg.connect(config.DATABASE_URL, row_factory=dict_row,
                                    connect_timeout=CONNECT_TIMEOUT, **_pg_addr(config.DATABASE_URL))
            except Exception:
                # a wrong IPv4 from DNS must not be the end of it: try the hostname as libpq would
                c = psycopg.connect(config.DATABASE_URL, row_factory=dict_row, connect_timeout=CONNECT_TIMEOUT)
        c.execute("SET search_path TO " + (sql.safe_ident(schema) + ", public" if schema else "public"))
        try:
            yield c
            c.commit()
        except Exception:
            try: c.rollback()
            except Exception: pass
            raise
        with _POOL_LOCK:
            if len(_POOL) < POOL_MAX: _POOL.append(c); c = None
    finally:
        if c is not None:
            try: c.close()
            except Exception: pass
        slot.release()

@contextmanager
def app_conn(path=None):
    """The application's own database: people, sessions, memberships, invites. Never a company's data,
    so on Postgres it is always the public schema, whatever company the request happens to be in."""
    if sql.backend() == "postgres":
        with _postgres(None) as c: yield c
        return
    c = sqlite3.connect(path or config.ACCOUNTS_DB, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

def aq(query, args=(), path=None):
    """A read against the application database."""
    with app_conn(path) as c:
        return [_row(r) for r in c.execute(sql.adapt(query), args)]

def aq1(query, args=(), path=None):
    rows = aq(query, args, path)
    return rows[0] if rows else None

def ax(query, args=(), path=None):
    """A write against the application database."""
    with app_conn(path) as c:
        return c.execute(sql.adapt(query), args)

@contextmanager
def conn():
    if sql.backend() == "postgres":
        with _postgres(tenancy.pg_schema(tenancy.active())) as c: yield c
        return
    c = sqlite3.connect(tenancy.db_path(), timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    try:
        yield c
        c.commit()
    finally:
        c.close()

def init():
    stmts = list(sql.statements(SCHEMA))
    if sql.backend() == "postgres":
        # One round trip for the whole schema. psycopg sends a parameterless multi-statement string over the
        # simple query protocol, and Postgres runs it as a single transaction, so a company is created whole
        # or not at all. One execute per table cost one network round trip each: a second next to the
        # database, and over 50 seconds for a signup when the app and the database are on different
        # continents, which a paying user reads as a broken product.
        with conn() as c:
            c.execute(";\n".join(stmts))
        return
    with conn() as c:          # sqlite3 refuses more than one statement per execute, and has no latency to remove
        for stmt in stmts: c.execute(stmt)

def new_id(p): return f"{p}_{uuid.uuid4().hex[:8]}"

def _row(r):
    if r is None: return None
    d = dict(r)
    for k in JSONF & d.keys():
        if isinstance(d[k], str):
            try: d[k] = json.loads(d[k])
            except ValueError: pass
    return d

def q(query, args=()):
    with conn() as c: return [_row(r) for r in c.execute(sql.adapt(query), args)]

def q1(query, args=()):
    r = q(query, args); return r[0] if r else None

def x(query, args=()):
    with conn() as c: c.execute(sql.adapt(query), args)

def _j(v): return json.dumps(v) if isinstance(v, (dict, list)) else v

def meta_put(k, v):
    """Write one key of the office's meta table. `INSERT OR REPLACE` is SQLite's spelling; Postgres needs
    ON CONFLICT, so the statement comes from the dialect module instead of being typed at each call site."""
    x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    x(sql.upsert("meta", ["k", "v"], ["k"]), (k, v))


def update(table, id_, **f):
    if not f: return
    cols = ", ".join(f"{k}=?" for k in f)
    x(f"UPDATE {table} SET {cols} WHERE id=?", (*[_j(v) for v in f.values()], id_))

# employees
def create_employee(name, role, jd, tools, skills=None, model=None):
    eid = new_id("emp")
    x("INSERT INTO employees(id,name,role,job_description,tools,skills,model) VALUES(?,?,?,?,?,?,?)",
      (eid, name, role, jd, json.dumps(tools), json.dumps(skills or []), model))
    return get_employee(eid)
def get_employee(eid): return q1("SELECT * FROM employees WHERE id=?", (eid,))
def employee_by_role(r):
    """The teammate a plan named, matched the way a model actually writes a name.

    The roster hands the model lines like "Karim — AI Researcher", so it answers with exactly that, and an
    exact-match lookup found nobody: every goal whose plan said "Karim — AI Researcher" or "Sara (Copywriter)"
    failed at planning with "no teammate", which reads to the customer as an office that cannot take work. The
    whole string is tried first, then the name and the role it was paired with."""
    raw = (r or "").strip()
    if not raw: return None
    candidates = [raw]
    for sep in (" — ", " – ", " - ", "|", ",", "("):
        if sep in raw:
            head, tail = raw.split(sep, 1)
            candidates.append(head.strip())
            candidates.append(tail.strip().rstrip(")").strip())
    for c in candidates:
        if not c: continue
        row = q1("SELECT * FROM employees WHERE lower(role)=lower(?) OR lower(name)=lower(?) ORDER BY "
                 + sql.insertion_order() + " LIMIT 1", (c, c))
        if row: return row
    return None
def list_employees(): return q("SELECT * FROM employees ORDER BY " + sql.insertion_order())

# goals
def create_goal(text, status="planning"):
    gid = new_id("goal")
    x("INSERT INTO goals VALUES(?,?,?,?,?)", (gid, text, status, None, time.time())); return gid
def update_goal(gid, status, report=None):
    x("UPDATE goals SET status=?, report=COALESCE(?,report) WHERE id=?", (status, report, gid))
def get_goal(gid): return q1("SELECT * FROM goals WHERE id=?", (gid,))
def list_goals(n=10): return q("SELECT * FROM goals ORDER BY created_at DESC LIMIT ?", (n,))

# tasks
def create_task(goal_id, title, description, owner_id, creator_id):
    """Returns None when the goal was deleted between the check and the insert (reset/delete racing a run)."""
    tid, now = new_id("task"), time.time()
    with conn() as c:
        cur = c.execute(sql.adapt("INSERT INTO tasks(id,goal_id,title,description,owner_id,creator_id,status,output,created_at,updated_at) "
                                  "SELECT ?,?,?,?,?,?,?,?,?,? WHERE EXISTS (SELECT 1 FROM goals WHERE id=?)"),
                        (tid, goal_id, title, description, owner_id, creator_id, "backlog", None, now, now, goal_id))
        if cur.rowcount == 0: return None
    return get_task(tid)
def get_task(tid): return q1("SELECT * FROM tasks WHERE id=?", (tid,))
def add_version(tid, output):
    """Keep the text a revision is about to replace, so 'what did it say before we fixed it' has an answer."""
    if output and str(output).strip():
        x("INSERT INTO task_versions(task_id,output,ts) VALUES(?,?,?)", (tid, output, time.time()))

def list_versions(tid):
    return q("SELECT id, ts, LENGTH(output) chars, output FROM task_versions WHERE task_id=? ORDER BY id DESC", (tid,))

def set_artefact(tid, kind, value, label=""):
    """The proof a task is done: something the owner can open, recorded on the task itself so the card, the
    gate and the API all read the same fact instead of three opinions about it."""
    x("UPDATE tasks SET artefact=?, artefact_kind=?, artefact_label=?, updated_at=? WHERE id=?",
      (value, kind, label or value, time.time(), tid))

def clear_artefact(tid):
    x("UPDATE tasks SET artefact=NULL, artefact_kind=NULL, artefact_label=NULL, updated_at=? WHERE id=?", (time.time(), tid))

# The bytes of a deliverable, kept in the database next to the row that names them.
#
# The task row said "done, file morning-brief.md" while the file itself lived on the container's disk, and a
# container's disk is wiped by every deploy, restart and idle spin-down. So the record outlived the evidence: the
# board showed a proof chip, the customer clicked it, and got "that file is not there". The row and the bytes have
# to have the same lifetime, and the only thing on this deployment that survives a deploy is the database.
#
# Base64, not the raw text: one column and one code path for any bytes, so a PNG deliverable later needs no schema
# change. 400 KB of text becomes about 533 KB, which both backends store without complaint.
_STORE_READY = set()

_REFUSALS_READY = set()
_PLAN_CACHE_READY = set()


def ensure_refusal_log():
    """The table a provider's refusals are written to, created on first use in any database.

    The counters in the router live in memory, so every deploy reset them and the day's row read "no refusals" on a
    day the office had spent the morning being refused. A metric that resets whenever the product ships is a metric
    that lies on exactly the days anyone looks."""
    key = ("pg", tenancy.pg_schema(tenancy.active())) if sql.backend() == "postgres" else ("sqlite", tenancy.db_path())
    if key in _REFUSALS_READY:
        return
    x("CREATE TABLE IF NOT EXISTS provider_refusals(id TEXT PRIMARY KEY, ts REAL, provider TEXT, "
      "reason TEXT, detail TEXT)")
    _REFUSALS_READY.add(key)


def log_refusal(provider, reason="", detail=""):
    try:
        ensure_refusal_log()
        x(sql.insert_or_replace("provider_refusals", ["id", "ts", "provider", "reason", "detail"]),
          # The id carries random bits: two refusals from the same provider in the same millisecond used to share an
          # id, and INSERT OR REPLACE quietly kept one of them - a day's refusals undercounted by however fast they
          # arrived.
          (f"ref_{int(time.time() * 1000)}_{provider}_{os.urandom(4).hex()}", time.time(), str(provider),
           str(reason)[:80], str(detail)[:300]))
    except Exception:
        pass                     # a metric is not worth failing a request over


def refusals_since(since):
    """{provider: count} of refusals recorded at or after `since`, or {} when the table is not there yet."""
    try:
        ensure_refusal_log()
        return {r["provider"]: r["n"] for r in q("SELECT provider, COUNT(*) AS n FROM provider_refusals "
                                                 "WHERE ts >= ? GROUP BY provider", (since,))}
    except Exception:
        return {}


def ensure_plan_cache():
    """The table a repeated plan is kept in, created on first use in any database.

    The demo's goals are asked again and again - by the owner testing, by visitors trying the same example - and
    every one of them paid for a fresh plan. A plan for the same words, with the same team, is the same plan: the
    second one is read instead of bought. Keyed by a digest, so the words themselves are not copied into a second
    table."""
    key = ("pg", tenancy.pg_schema(tenancy.active())) if sql.backend() == "postgres" else ("sqlite", tenancy.db_path())
    if key in _PLAN_CACHE_READY:
        return
    x("CREATE TABLE IF NOT EXISTS plan_cache(id TEXT PRIMARY KEY, plan TEXT, hits INTEGER, ts REAL)")
    _PLAN_CACHE_READY.add(key)


def plan_cache_get(k):
    """The stored plan for this key, or None. Reading it counts as a hit."""
    try:
        ensure_plan_cache()
        rows = q("SELECT plan, hits FROM plan_cache WHERE id = ?", (k,))
        if not rows:
            return None
        x(sql.insert_or_replace("plan_cache", ["id", "plan", "hits", "ts"]),
          (k, rows[0]["plan"], int(rows[0].get("hits") or 0) + 1, time.time()))
        return rows[0]["plan"]
    except Exception:
        return None


def plan_cache_put(k, plan_json):
    """Remember a plan that produced tasks, so the same request does not pay for it twice."""
    try:
        ensure_plan_cache()
        x(sql.insert_or_replace("plan_cache", ["id", "plan", "hits", "ts"]), (k, plan_json, 0, time.time()))
    except Exception:
        pass


def plan_cache_hits_since(since):
    """How many times a stored plan was reused at or after `since`."""
    try:
        ensure_plan_cache()
        return int((q1("SELECT COALESCE(SUM(hits),0) n FROM plan_cache WHERE ts >= ?", (since,)) or {}).get("n") or 0)
    except Exception:
        return 0


def ensure_artefact_store():
    """Create the store in this database if it predates the table.

    A workspace's database is created when the workspace is, so an office that already existed has a schema
    without artefact_files. init() runs the CREATE for a new one; this covers the databases that were made
    before this table existed, once per database per process rather than on every board render."""
    key = ("pg", tenancy.pg_schema(tenancy.active())) if sql.backend() == "postgres" else ("sqlite", tenancy.db_path())
    if key in _STORE_READY:
        return
    try:
        x("CREATE TABLE IF NOT EXISTS artefact_files(task_id TEXT, name TEXT, body TEXT, ctype TEXT, bytes INTEGER, "
          "created_at REAL, PRIMARY KEY(task_id, name))")
    except Exception:
        return            # a read path must not fail because it could not migrate; it answers "no bytes here"
    _STORE_READY.add(key)


def save_artefact_bytes(tid, name, data, ctype):
    """Keep one deliverable's bytes where a deploy cannot reach them."""
    ensure_artefact_store()
    x(sql.upsert("artefact_files", ["task_id", "name", "body", "ctype", "bytes", "created_at"],
                 ["task_id", "name"]),
      (tid, name, base64.b64encode(data).decode("ascii"), ctype, len(data), time.time()))

def load_artefact_bytes(tid, name):
    """(bytes, content type) from the database, or (None, None) when this task has no such file."""
    ensure_artefact_store()
    r = q1("SELECT body, ctype FROM artefact_files WHERE task_id=? AND name=?", (tid, name))
    if not r or not r.get("body"):
        return None, None
    try:
        return base64.b64decode(r["body"]), r.get("ctype")
    except (ValueError, TypeError):
        return None, None

def has_artefact_bytes(tid, name):
    """Whether the store holds these bytes. One row read, for a caller that only needs the answer."""
    ensure_artefact_store()
    return bool(q1("SELECT 1 AS found FROM artefact_files WHERE task_id=? AND name=?", (tid, name)))

def stored_artefact_names():
    """Every (task id, file name) whose bytes are in the database, in one query.

    The board asks this once per render instead of once per card: a page of sixty tasks would otherwise be sixty
    round trips to a database that may be on another continent."""
    ensure_artefact_store()
    return {(r["task_id"], r["name"]) for r in q("SELECT task_id, name FROM artefact_files")}

def delete_artefact_bytes(tid, name=None):
    ensure_artefact_store()
    if name is None: x("DELETE FROM artefact_files WHERE task_id=?", (tid,))
    else: x("DELETE FROM artefact_files WHERE task_id=? AND name=?", (tid, name))

def update_task(tid, status, output=None):
    x("UPDATE tasks SET status=?, output=COALESCE(?,output), updated_at=? WHERE id=?", (status, output, time.time(), tid))
def list_tasks(goal_id=None, limit=200):
    if goal_id: return q("SELECT * FROM tasks WHERE goal_id=? ORDER BY created_at", (goal_id,))
    return q("SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,))

# runs / audit / usage
def log_run(run_id, emp_id, task_id, goal_id, steps, i, o, status, error=None):
    x(sql.insert_or_replace("runs", ["id", "employee_id", "task_id", "goal_id", "steps", "input_tokens",
                                     "output_tokens", "status", "error", "created_at"]),
      (run_id, emp_id, task_id, goal_id, steps, i, o, status, error, time.time()))
def log_tool(run_id, emp_id, tool, args, result, goal_id=None, task_id=None):
    """Append-only: this row is the record of what an agent did, so nothing in the app deletes it."""
    x("INSERT INTO audit_log(run_id,employee_id,tool,args,result_preview,ts,goal_id,task_id,user_id) VALUES(?,?,?,?,?,?,?,?,?)",
      (run_id, emp_id, tool, json.dumps(args)[:2000], str(result)[:300], time.time(), goal_id, task_id, tenancy.acting_user()))
def usage_summary(goal_id):
    return q1("SELECT COUNT(*) n, COALESCE(SUM(input_tokens),0) i, COALESCE(SUM(output_tokens),0) o FROM runs WHERE goal_id=?", (goal_id,))
def usage_by_employee():
    return q("SELECT e.id, e.name, e.role, COUNT(r.id) runs, COALESCE(SUM(r.input_tokens),0) i, COALESCE(SUM(r.output_tokens),0) o, "
             "COALESCE(SUM(CASE WHEN r.status<>'ok' THEN 1 ELSE 0 END),0) failed FROM employees e LEFT JOIN runs r ON r.employee_id=e.id GROUP BY e.id ORDER BY e." + sql.insertion_order())

# approvals
def create_approval(kind, summary, payload, requested_by):
    aid = new_id("apr")
    x("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?,?)",
      (aid, kind, summary, json.dumps(payload), requested_by, "pending", None, time.time(), None, tenancy.acting_user()))
    return get_approval(aid)
def get_approval(aid): return q1("SELECT * FROM approvals WHERE id=?", (aid,))
def list_approvals(status=None):
    if status: return q("SELECT * FROM approvals WHERE status=? ORDER BY created_at", (status,))
    return q("SELECT * FROM approvals ORDER BY created_at DESC LIMIT 50")
def list_decided(limit=20):
    """Approvals that are already approved, rejected or failed: the decision record the user cannot currently see."""
    return q("SELECT * FROM approvals WHERE status!='pending' ORDER BY resolved_at DESC LIMIT ?", (limit,))

def resolve_approval(aid, status, result=None):
    x("UPDATE approvals SET status=?, result=?, resolved_at=? WHERE id=?", (status, result, time.time(), aid))

# chat history / notes
def add_message(emp_id, role, content): x("INSERT INTO messages(employee_id,role,content,ts) VALUES(?,?,?,?)", (emp_id, role, content, time.time()))
def history(emp_id, limit=20):
    rows = q("SELECT role,content FROM messages WHERE employee_id=? ORDER BY id DESC LIMIT ?", (emp_id, limit))[::-1]
    while rows and rows[0]["role"] != "user": rows.pop(0)       # history must start with a user turn
    return rows
def add_note(emp_id, text): x("INSERT INTO notes(employee_id,text,ts) VALUES(?,?,?)", (emp_id, text[:1000], time.time()))
def recent_notes(emp_id, n=8): return [r["text"] for r in q("SELECT text FROM notes WHERE employee_id=? ORDER BY id DESC LIMIT ?", (emp_id, n))][::-1]
def search_notes(emp_id, query, n=8):
    words = [w for w in query.lower().split() if len(w) > 2]
    rows = q("SELECT text FROM notes WHERE employee_id=? ORDER BY id DESC LIMIT 200", (emp_id,))
    scored = sorted(((sum(w in r["text"].lower() for w in words), r["text"]) for r in rows), reverse=True)
    return [t for s, t in scored if s > 0][:n]

# schedules / meetings / evals
def add_schedule(name, emp_id, prompt, interval_s, enabled=0):
    sid = new_id("sch")
    x("INSERT INTO schedules VALUES(?,?,?,?,?,?,?)", (sid, name, emp_id, prompt, interval_s, time.time() + interval_s, enabled)); return sid
def list_schedules(): return q("SELECT * FROM schedules ORDER BY " + sql.insertion_order())
def due_schedules(now): return q("SELECT * FROM schedules WHERE enabled=1 AND next_run<=?", (now,))
def create_meeting(topic, participants):
    mid = new_id("mtg")
    x("INSERT INTO meetings VALUES(?,?,?,?,?,?,?,?)", (mid, topic, json.dumps(participants), "[]", None, "running", None, time.time())); return mid
def get_meeting(mid): return q1("SELECT * FROM meetings WHERE id=?", (mid,))
def add_eval(task_id, score, details): x("INSERT INTO evals(task_id,score,details,ts) VALUES(?,?,?,?)", (task_id, score, json.dumps(details), time.time()))
def eval_summary(): return q1("SELECT COUNT(*) n, COALESCE(AVG(score),0) avg FROM evals")


def prune_orphans():
    """Drop rows whose goal or task no longer exists: a run that was in flight when work was deleted."""
    with conn() as c:
        c.execute("DELETE FROM tasks WHERE goal_id NOT IN (SELECT id FROM goals)")
        c.execute("DELETE FROM runs WHERE task_id IS NOT NULL AND task_id NOT IN (SELECT id FROM tasks)")
        c.execute("DELETE FROM runs WHERE goal_id IS NOT NULL AND goal_id NOT IN (SELECT id FROM goals)")
        c.execute("DELETE FROM evals WHERE task_id NOT IN (SELECT id FROM tasks)")
        c.execute("DELETE FROM task_versions WHERE task_id NOT IN (SELECT id FROM tasks)")
        c.execute("DELETE FROM artefact_files WHERE task_id NOT IN (SELECT id FROM tasks)")
        # audit_log is append-only on purpose: it records what happened, including work later deleted

def delete_task(tid):
    with conn() as c:
        for query, args in (("DELETE FROM runs WHERE task_id=?", (tid,)), ("DELETE FROM evals WHERE task_id=?", (tid,)),
                            ("DELETE FROM task_versions WHERE task_id=?", (tid,)), ("DELETE FROM artefact_files WHERE task_id=?", (tid,)),
                            ("DELETE FROM tasks WHERE id=?", (tid,))):
            c.execute(sql.adapt(query), args)

def delete_goal(gid):
    """Remove a goal with its tasks, runs, audit rows and evals. Employees, skills and company are untouched."""
    for t in q("SELECT id FROM tasks WHERE goal_id=?", (gid,)): delete_task(t["id"])
    with conn() as c:
        c.execute(sql.adapt("DELETE FROM runs WHERE goal_id=?"), (gid,))
        c.execute(sql.adapt("DELETE FROM goals WHERE id=?"), (gid,))
    prune_orphans()

def reset_work():
    """Clear all work (goals, tasks, runs, reports, approvals, chats, meetings). Keeps the team, skills and company."""
    with conn() as c:
        for table in ("evals", "task_versions", "runs", "tasks", "goals", "approvals", "messages", "meetings",
                      "artefact_files"):
            c.execute(f"DELETE FROM {table}")
    prune_orphans()

def reset_team():
    """Clear the people and their private notes and chats, and keep every goal, task, report and audit row.
    One of the two axes of reset: what the office knows, versus who is in it."""
    with conn() as c:
        for table in ("messages", "notes", "employees"):
            c.execute(f"DELETE FROM {table}")

def audit_rows(limit=500):
    return q("SELECT a.id, a.ts, a.employee_id, e.name, e.role, a.tool, a.args, a.result_preview, a.goal_id, a.task_id, a.user_id "
             "FROM audit_log a LEFT JOIN employees e ON e.id=a.employee_id ORDER BY a.id DESC LIMIT ?", (limit,))

def migrate_audit_columns():
    """Older databases have an audit_log without the goal/task/user columns."""
    with conn() as c:
        for col in ("goal_id", "task_id", "user_id"): sql.add_column(c, "audit_log", col)
        sql.add_column(c, "approvals", "requested_by_user")
        for col in ("artefact", "artefact_kind", "artefact_label"): sql.add_column(c, "tasks", col)

def search_work(query, n=20):
    """Case-insensitive substring search over task titles/outputs and goal reports."""
    like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    t = q("SELECT id, goal_id, title, output, owner_id FROM tasks WHERE title LIKE ? ESCAPE '\\' OR output LIKE ? ESCAPE '\\' ORDER BY updated_at DESC LIMIT ?", (like, like, n))
    g = q("SELECT id, text, report FROM goals WHERE text LIKE ? ESCAPE '\\' OR report LIKE ? ESCAPE '\\' ORDER BY created_at DESC LIMIT ?", (like, like, n))
    return t, g
