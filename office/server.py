import json, os
"""HTTP + SSE server (stdlib only). Run: python -m office.server"""
import collections, contextlib, hmac, io, json, os, queue, re, threading, time, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from . import agents, approvals, artefacts, catalog, company, config, db, evals, events, intent, jdc, meetings, orchestrator, scheduler, seed, skills, tenancy, tools as toolset, version
from .llm import get_llm

WEB = Path(__file__).resolve().parent.parent / "web"
MAX_BODY = 65536
COOKIE = "office_token"
GUEST_COOKIE = "office_guest"

# Shown to a visitor who is not signed in. It says what is true: the office is a demo, the work is not kept,
# and there is a way to get a real one. Sticky and first in the body, because a notice under the fold is not a notice.
DEMO_BANNER = ("<style>@media(max-width:640px){.dm-bn{padding:6px 10px!important;font-size:12px!important;gap:8px!important}"
               ".dm-bn .dm-en{display:none}}@media(max-width:640px){.dm-bn .dm-ar{font-size:12px}}</style>"
               "<div class=\"dm-bn\" style=\"position:sticky;top:0;z-index:9999;background:#2a1f00;color:#ffd479;"
               "padding:10px 16px;font:14px/1.5 system-ui,sans-serif;display:flex;gap:14px;align-items:center;"
               "justify-content:center;flex-wrap:wrap;border-bottom:1px solid #5c4700\">"
               "<span class=\"dm-ar\" dir=\"rtl\">ده مكتب تجريبي - شغلك مش محفوظ. جرّب هدف واحد.</span>"
               "<span class=\"dm-en\">Demo office - your work is not saved. One goal per visit.</span>"
               "<a href=\"#signin\" style=\"background:#ffd479;color:#151004;padding:5px 12px;border-radius:6px;"
               "text-decoration:none;font-weight:600\">سجّل حسابك / Sign up</a></div>").encode()
_sem = None

# Per-IP request budget (sliding 60s window). 0 disables the limit.
# POST is the expensive one: every POST can start a goal, a meeting or a chat run.
_RATE_LOCK = threading.Lock()
_RATE = {}                      # (ip, method) -> deque[float]

def rate_bucket(path):
    """Which lane a write is counted in. Talking to an employee and setting the office up are different work:
    a busy chat must never be the reason a skill cannot be saved or a task cannot be restarted."""
    if path.startswith(("/api/signup", "/api/login", "/api/recover", "/api/password")):
        return "auth"
    if path.startswith(("/api/chat", "/api/meetings")):
        return "talk"
    if re.match(r"/api/tasks/[\w-]+/(revise|retry)$", path) or path.startswith("/api/approvals/"):
        return "work"
    if path.startswith(("/api/skills", "/api/company", "/api/catalog", "/api/goals")):
        return "setup"
    return "other"

def rate_ok(who, method, bucket="other"):
    """The pace is counted per session and per lane, not per address: an office of ten people behind one office
    connection must not lock each other out, and a busy chat must not close the rest of the product."""
    limit = config.RATE_LIMIT_POST if method == "POST" else config.RATE_LIMIT_GET
    if limit <= 0: return True
    now = time.time(); key = (who, method, bucket)
    with _RATE_LOCK:
        dq = _RATE.get(key)
        if dq is None: dq = _RATE[key] = collections.deque()
        while dq and now - dq[0] > 60: dq.popleft()
        if len(dq) >= limit: return False
        dq.append(now)
        if len(_RATE) > 4096:                      # keep the table from growing without bound
            for k in [k for k, v in _RATE.items() if not v]: _RATE.pop(k, None)
    return True

def reset_rate():
    with _RATE_LOCK: _RATE.clear()

_accounts = None
_AUTH_TRIES = {}            # ip -> [timestamps] for sign-in and recovery. In memory: gone on restart, per instance.
AUTH_WINDOW = 300          # seconds a failed attempt keeps counting against an address or an account
AUTH_MAX = 10              # failures from one address in the window before it is refused
AUTH_MAX_ACCOUNT = 5       # failures against one account in the window before it is refused
_AUTH_ACCOUNT = {}         # email -> [timestamps of failures]

def accounts():
    global _accounts
    if _accounts is None:
        from .accounts import Accounts
        _accounts = Accounts(config.ACCOUNTS_DB)
    return _accounts

_REFUSALS = {}             # code -> count, so "how often are we saying no" is a number and not a feeling
def note_refusal(code, path, ip, msg):
    """Every refusal leaves a line: what was asked for, from where, and why it was refused. A refusal nobody
    can see is how a broken sign-in or a probing script goes unnoticed for weeks."""
    key = int(code)
    with _GOAL_LOCK:
        _REFUSALS[key] = _REFUSALS.get(key, 0) + 1
    try:
        print(f"refused {code} {path} from {ip}: {msg}", flush=True)
    except Exception:
        pass

_GOAL_TRIES = {}          # who -> [timestamps], so one visitor cannot spend the account's daily model budget
_GOAL_LOCK = threading.Lock()
_ANON_DAY = {"day": None, "n": 0}


def reset_goal_rate():
    with _GOAL_LOCK:
        _GOAL_TRIES.clear(); _ANON_DAY.update(day=None, n=0)


FREE_POSTS = ("/api/signup", "/api/signin", "/api/signout", "/api/reset", "/api/password")


def _fit_skills(spec):
    """Keep only skills this office actually has. A compiled role must not fail to hire because the library is
    missing one entry, and it must never name a skill the employee cannot load."""
    have = skills.list_skills()
    spec["skills"] = [s for s in spec.get("skills", []) if s in have]
    if not spec["skills"]:
        spec["skills"] = [n for n in ("deliverable-qa", "sop-writing", "weekly-report") if n in have][:1]
    return spec


def wants_own_office(path):
    """Which requests give a visitor a copy of their own.

    The page shell and the health check need no company data, and a monitor pinging us every minute must not mint
    an office each time. Signing up, signing in and recovery are left out too: the person is about to have an
    office of their own, and building one first left a dead copy behind for every account ever created."""
    if path.startswith(("/api/signup", "/api/login", "/api/recover", "/api/password")):
        return False
    return path.startswith("/api/") and path != "/api/health"

def free_post(path):
    """The only POSTs that may run without an allowance. Everything else is treated as work that can spend
    the model, so a route added tomorrow is gated by default rather than by remembering to add a check."""
    return path in FREE_POSTS or path.startswith("/api/skills/") \
        or bool(re.fullmatch(r"/api/invites/[\w-]+/accept", path)) \
        or bool(re.fullmatch(r"/api/approvals/[\w-]+/(approve|reject)", path))


def _account_name():
    """The name of the account behind this request, or "" for a visitor.

    The office's owner used to default to one hardcoded name, which meant every new customer's office was
    named after the same person until they noticed. An office belongs to whoever signed up for it."""
    try:
        uid = tenancy.acting_user()
        u = accounts().get_user(uid) if uid else None
        return ((u or {}).get("name") or "").strip()
    except Exception:
        return ""


def budget_spent():
    """Stop before the model budget runs out, not after.

    The header shows "LLM calls today = N/50" and nothing enforced it: an office that crossed the line kept
    calling the provider, the provider answered 429, and the task turned red a minute later. The person was shown
    a number that had no effect on anything. The count is the same one the header reads, and the refusal is
    answered in the POST they are waiting on, so they are told what happened and when it resets.
    """
    limit = config.daily_limit()
    if limit <= 0:
        return                       # no budget configured (a paid key, or a deployment that does not meter)
    used = evals.calls_today()
    if used >= limit:
        # round, not int: int() shaves the fraction of a second off the next UTC midnight, and the page then renders
        # "1:59 AM your time" for a budget that resets at 2:00. The screenshot is what caught it.
        # Same words the header uses, because the person hitting the wall should see the sentence they were already
        # being shown, and counted in what is left rather than what is spent, since that is the number they act on.
        raise Err(429, f"today's model budget is used up: {max(0, limit - used)} of {limit} calls left today. "
                       f"Nothing was started.",
                 {"resets_at": round(time.time() - time.time() % 86400 + 86400), "calls_left": max(0, limit - used),
                  "daily_limit": limit})


def goals_started_this_month():
    """How many goals this workspace has started since the first of the month, in UTC.

    The product limit is goals per month because that is what the plan sells; a daily goal cap turned a customer who
    had bought forty goals into someone who could run two, and the refusal arrived in the middle of their work."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    start = datetime(now.year, now.month, 1, tzinfo=timezone.utc).timestamp()
    return int(db.q1("""SELECT count(*) AS n FROM goals g WHERE g.created_at >= ? AND g.status <> 'queued'
                        AND NOT (g.status = 'failed' AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.goal_id = g.id))""",
                     (start,))["n"])


def goals_started_today():
    """How many goals this workspace has started since UTC midnight, the boundary the model budget also resets at.

    A goal whose planning never happened did not start any work, so it does not spend the day: a provider quota or a
    bad key used to cost the customer their only free goal, with nothing to show for it. Counted from the goals table
    so the header and the refusal cannot drift apart, as before."""
    midnight = time.time() - time.time() % 86400
    return int(db.q1("""SELECT count(*) AS n FROM goals g WHERE g.created_at >= ? AND g.status <> 'queued'
                        AND NOT (g.status = 'failed' AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.goal_id = g.id))""",
                     (midnight,))["n"])


def goal_plan():
    """The plan this workspace is on and the pace it carries. Accounts off means a private install: not metered here."""
    if not config.ACCOUNTS:
        return {"plan": "unmetered", "goals_today": 0, "goals_per_day": 0}
    if not tenancy.active():
        # The open demo is not a customer's office, so it carries no plan line and no pace of its own.
        return {"plan": "demo", "goals_today": 0, "goals_per_day": 0}
    if tenancy.is_guest(tenancy.active()):
        # A visitor's copy is paced by its own one-goal flag, not by the hosted plan. The board it inherits already
        # carries the showcase's goal, and counting that against the visitor refused the first goal they clicked.
        return {"plan": "demo", "goals_today": 0, "goals_per_day": 0}
    plan = tenancy.Memberships().plan(tenancy.active())
    # A hosted plan is capped per month, not per day. goals_per_day stays in the payload as 0 so a client that still
    # reads it shows no daily wall, and the monthly line carries the real limit.
    monthly = config.GOALS_PER_MONTH if plan == tenancy.FREE_PLAN else 0
    return {"plan": plan, "goals_today": goals_started_today(), "goals_per_day": 0,
            "goals_this_month": goals_started_this_month(), "goals_per_month": monthly}


def plan_throttled():
    """The hosted plan's pace, enforced before anything is created and answered in the request being waited on.

    The count comes from the goals table itself, so the number in the header and the number that refuses work
    cannot drift apart. A paid workspace, and a private install with accounts off, is not capped here."""
    if config.ACCOUNTS and tenancy.active() in config.TEST_TENANTS:
        return                       # our own test offices: they never spend a customer's plan
    st = goal_plan()
    cap = st.get("goals_per_month") or 0
    # The owner's rule: a customer never sees a usage cap, and never waits on one either. The count is still
    # computed and reported (it is how we price and how we size capacity), but it does not stop a goal: a goal
    # that is refused or queued until the 1st is the same wall in slower motion. What limits the pace is the
    # queue for provider capacity, which drains by itself, not a number that resets on a calendar.
    return


QUEUED = "queued"


def queue_goal(text, why):
    """Keep the goal and tell the owner when it will run, instead of refusing it.

    The row is the queue. A thread would not survive the deploy that happens several times a day, and a promise
    the page makes to the owner has to survive it."""
    gid = db.create_goal(text)
    db.update_goal(gid, QUEUED, why)
    events.emit("goal_queued", goal_id=gid, text=text, why=why)
    return gid


_ARABIC = re.compile(r"[\u0600-\u06ff]")


def _legs_open():
    """Whether any provider could actually answer a task right now.

    Read through the router's own rules (closed for its own day, or its counter spent), so this cannot disagree with
    what complete() will do a second later. Mock mode has no providers by design and is not a closed office."""
    if config.LLM_PROVIDER == "mock":
        return True
    try:
        from . import llm as _llm
        return bool(_llm.open_legs(tools=True))
    except Exception:
        return True                     # an unreadable router is not evidence of a closed one


def _closed_text(text):
    """What a person is told when the office has no capacity left today, in the language they wrote in."""
    reset = time.strftime("%H:%M", time.localtime(orchestrator._resume_at()))
    if _ARABIC.search(text or ""):
        return (f"الخدمة وصلت لحدّها اليوم من مزوّدي النماذج، فمش هبدأ الشغل ده وأوعدك بملف مش هيطلع. "
                f"الحصة بتتجدّد بعد منتصف الليل (حوالي {reset})، تعالى بعدها والهدف هيشتغل من أوله.")
    return (f"Every model provider behind the office is at its own limit for today, so this work will not start now "
            f"and I will not take it and hold it until midnight. The allowance resets after midnight (around {reset}); "
            f"come back then and the goal runs from the start.")


def _drain_targets():
    """Every company whose queued goals this drain may start.

    With accounts off there is one office and it is the default database. With accounts on, each company has its
    own, so the drain has to walk them: reading one database and calling it "the queue" is how a customer's queued
    goal stayed queued forever while the page told them it would start by itself."""
    if not config.ACCOUNTS:
        return [None]
    try:
        return [t for t in tenancy.store().list() if t]
    except Exception:
        return []


def resume_all_tenants(llm=None):
    """Start the parked tasks of every company, not just the one this process happens to be pointed at.

    resume_waiting() reads the tasks in the open database. The loop that calls it runs outside any request, so with
    accounts on it only ever saw the default office: a task parked in a customer's workspace - "it resumes by itself
    around 00:15" - never came back, and the sentence was a promise nothing kept. The drain already walks the
    companies for exactly this reason; the resume has to walk them too."""
    started, targets, saw = [], [], 0
    companies = _drain_targets()
    # An empty company list must not mean "nothing to do": with accounts on, that is how every customer's parked
    # task sat for an hour while the page named a time. Fall back to the open database and record that it happened.
    if not companies:
        companies, fell_back = [None], True
    else:
        fell_back = False
    for tid in companies:
        targets.append(tid or "default")
        try:
            if tid is None:
                waiting = len(db.q("SELECT id FROM tasks WHERE status='waiting'"))
                saw += waiting
                started.extend(orchestrator.resume_waiting(llm))
                # Written inside the office it describes, so reading one workspace's metrics answers the question
                # for that workspace instead of for whichever database the loop happened to open.
                db.meta_put("last_resume", json.dumps({"at": int(time.time()), "tenants": targets,
                                                       "fell_back": fell_back, "waiting_seen": waiting,
                                                       "started": started[-20:]}))
            else:
                with tenancy.scoped(tid, None):
                    waiting = len(db.q("SELECT id FROM tasks WHERE status='waiting'"))
                    saw += waiting
                    got = orchestrator.resume_waiting(llm)
                    started.extend(got)
                    db.meta_put("last_resume", json.dumps({"at": int(time.time()), "tenant": tid,
                                                           "waiting_seen": waiting, "started": got[-20:]}))
        except Exception as e:
            events.emit("error", message=f"task resume failed for {tid or 'this office'}: {type(e).__name__}: {e}"[:300])
    # What the loop saw, kept where it can be read from outside: "the task resumes by itself" is a promise, and a
    # promise nobody can check is how a parked task sat for twenty minutes while the page named a time.
    try:
        db.meta_put("last_resume", json.dumps({"at": int(time.time()), "tenants": targets,
                                               "waiting_seen": saw, "started": started[:20]}))
    except Exception:
        pass
    return started


def drain_queue(llm=None, start=None):
    """Start queued goals, inside each company's own data, while the plan allows it.

    Called at boot and every few minutes after. Everything it needs is read from the table on each call, so a
    restart changes nothing: the goal is still queued, the counter is still the counter, and the next call starts it.
    A company that cannot be opened is skipped rather than taking the whole drain down."""
    started = []
    for tid in _drain_targets():
        try:
            with tenancy.scoped(tid, None):
                started.extend(_drain_one_company(llm, start))
        except Exception as e:
            events.emit("error", message=f"queue drain failed for {tid or 'this office'}: {type(e).__name__}: {e}"[:300])
    return started


def _drain_one_company(llm=None, start=None):
    started = []
    while True:
        st = goal_plan()
        # Count what this call has already started, not only what the table reports: a start this loop made must
        # spend the allowance here even when the plan it re-reads has not caught up yet.
        if st["goals_per_day"] and st["goals_today"] + len(started) >= st["goals_per_day"]: return started
        q = db.q("SELECT id, text FROM goals WHERE status=? ORDER BY created_at", (QUEUED,))
        if not q: return started
        # A goal that parked because every provider refused carries the time it may be asked again. Starting it
        # before that time spends a model call to collect the same refusal, and turns a wait into a failure.
        now = time.time()
        # A goal whose work is parked comes back task by task (resume_waiting), not by being planned again: starting
        # it here would re-plan a goal that already produced a file and duplicate work the customer was told was
        # done. Only a goal parked before it had any work needs the drain.
        ready = [g for g in q if orchestrator.goal_resume_at(g["id"]) <= now
                 and not db.q1("SELECT id FROM tasks WHERE goal_id=? AND status='waiting' LIMIT 1", (g["id"],))]
        if not ready: return started
        g = ready[0]
        db.update_goal(g["id"], "in_progress", None)
        events.emit("goal_started", goal_id=g["id"], text=g["text"], from_queue=True)
        if start: start(g["id"], g["text"])
        else: spawn(orchestrator.run_goal, g["text"], llm or get_llm(), g["id"], key=g["id"])
        started.append(g["id"])


def spend_throttled(ip, user):
    """Every POST that can spend the model passes here. With accounts on, the open demo is read-only:
    a visitor may look, and only a session may start work. A signed-in caller gets an hourly allowance,
    so one account with a script cannot spend the whole daily budget either."""
    if not config.ACCOUNTS:
        budget_spent()               # single-tenant: no session to check, but the model budget still runs out
        return
    if not user:
        # No anonymous caller spends a model call, whatever route they found: the demo is a finished run to read,
        # and the lever that costs money belongs to an account.
        raise Err(401, "sign in to start work: the open demo is read-only. Create an account to run a goal.")
    budget_spent()
    now = time.time()
    with _GOAL_LOCK:
        key, window, limit = "u:" + str(user), 3600, config.GOALS_PER_HOUR_USER
        tries = [t for t in _GOAL_TRIES.get(key, []) if now - t < window]
        if len(tries) >= limit:
            _GOAL_TRIES[key] = tries
            raise Err(429, "too many requests this hour. Your allowance resets within the hour.")
        tries.append(now); _GOAL_TRIES[key] = tries


def session_required(what):
    """Routes that show a company's own record: the audit trail and the live event stream. The open demo
    lets a stranger look at the product, not at the work someone else is doing or the trail of it."""
    if not config.ACCOUNTS:
        return
    if not tenancy.acting_user():
        raise Err(401, "sign in to read " + what)


def auth_throttled(ip):
    now = time.time()
    with _RATE_LOCK:
        tries = [t for t in _AUTH_TRIES.get(ip, []) if now - t < AUTH_WINDOW]
        _AUTH_TRIES[ip] = tries
        if len(tries) >= AUTH_MAX: return True
        tries.append(now)
    return False

def _recent(bucket, key, now):
    """The failures still inside the window for one key, dropping the bucket when it empties."""
    tries = [t for t in bucket.get(key, []) if now - t < AUTH_WINDOW]
    if tries: bucket[key] = tries
    else: bucket.pop(key, None)
    return tries

def auth_wait(ip, email=""):
    """How long to hold an authentication attempt before answering it.

    0 for the first couple of typos, then a growing delay, and -1 once this address or this account has spent
    its failures for the window. Counting per address alone lets one account be guessed from many addresses,
    and lets one noisy address lock out everyone behind it, so both are counted and an account counts double."""
    now = time.time(); key = (email or "").strip().lower()
    with _RATE_LOCK:
        by_ip = _recent(_AUTH_TRIES, ip, now)
        by_acct = _recent(_AUTH_ACCOUNT, key, now) if key else []
    if len(by_ip) >= AUTH_MAX or len(by_acct) >= AUTH_MAX_ACCOUNT: return -1
    worst = max(len(by_ip), len(by_acct) * 2)
    if worst <= 2: return 0
    return min(0.25 * (2 ** (worst - 2)), 4.0)

def auth_failed(ip, email=""):
    """Record one failed attempt, so a wrong password costs time and eventually gets refused."""
    now = time.time(); key = (email or "").strip().lower()
    with _RATE_LOCK:
        _AUTH_TRIES.setdefault(ip, []).append(now)
        if key: _AUTH_ACCOUNT.setdefault(key, []).append(now)
        if len(_AUTH_TRIES) > 4096:
            for k in [k for k in list(_AUTH_TRIES) if not _recent(_AUTH_TRIES, k, now)]:
                _AUTH_TRIES.pop(k, None)

def auth_cleared(ip, email=""):
    """A successful sign-in clears the record, so someone who mistyped twice is not slowed down afterwards."""
    key = (email or "").strip().lower()
    with _RATE_LOCK:
        _AUTH_TRIES.pop(ip, None)
        if key: _AUTH_ACCOUNT.pop(key, None)

def disposition(name):
    """A Content-Disposition that survives a file name in Arabic.

    An HTTP header is latin-1, so an Arabic file name put in it straight raises on encode and the download answers
    502 - a customer who asked for a Word file in Arabic could not open it. RFC 5987 carries the real name, and the
    plain `filename` keeps the ASCII fallback every client understands."""
    from urllib.parse import quote
    name = str(name or "download")
    ascii_name = name.encode("ascii", "ignore").decode().replace('"', "") or "download"
    return f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


def csrf_for(session_token, secret):
    """Stateless CSRF token bound to the session, so a cross-site form cannot replay a cookie."""
    return hmac.new(secret.encode(), (session_token or "").encode(), "sha256").hexdigest()[:32]

_slots = {}          # goal id -> "queued" | "running", so the UI can say which instead of "planning" forever
_waiting = {}        # account -> [goal ids] in arrival order, so a waiting goal can say where it is
_account_sems = {}   # account -> its share of the slots, so one account cannot take all of them
_QUEUE_LOCK = threading.Lock()

_reconciled = set()  # tenants whose stale rows this process has already settled


def reconcile_stale_work():
    """Nothing can legitimately be running in a process that has just booted.

    A restart mid-goal used to leave a task saying in_progress forever, a goal saying in_progress with no report, and
    a retry refused with "task is already running": a customer told their work is still running, then told it cannot
    be run again. The state is provably stale the moment this process starts, so it is settled per tenant the first
    time this process touches that tenant. A boot-time truth, not a job system.
    """
    tenant = tenancy.active()
    with _QUEUE_LOCK:
        if tenant in _reconciled: return
        _reconciled.add(tenant)
    msg = ("the service restarted while this was running, so it stopped part way. "
           "Retry it to run it again from the start.")
    try:
        for t in db.q("SELECT id FROM tasks WHERE status='in_progress'"):
            db.update_task(t["id"], "failed")
        for g in db.q("SELECT id FROM goals WHERE status IN ('in_progress', 'planning')"):
            live = db.q("SELECT id FROM tasks WHERE goal_id=? AND status IN ('backlog', 'in_progress')", (g["id"],))
            if not live:
                db.update_goal(g["id"], "failed", msg)
    except Exception:
        # No tables yet, or a database that is not reachable: leave it unreconciled and try again on the next
        # request. Refusing to serve because a cleanup could not run would be worse than the row it was cleaning up.
        with _QUEUE_LOCK:
            _reconciled.discard(tenant)


def _account_sem(tenant):
    """The account's own share of the slots. Before this, one customer starting three goals held every slot the
    deployment had and everyone else waited behind them with no limit on how long."""
    with _QUEUE_LOCK:
        s = _account_sems.get(tenant)
        if s is None:
            s = _account_sems[tenant] = threading.BoundedSemaphore(max(1, config.MAX_GOALS_PER_ACCOUNT))
        return s


def _positions(tenant):
    """Where each waiting goal is in this account's own line. A page that says only "queued" tells the person
    nothing they can act on; "queued, position 2" tells them whether to wait or come back."""
    with _QUEUE_LOCK:
        return {k: i + 1 for i, k in enumerate(_waiting.get(tenant, []))}


def spawn(fn, *a, key=None):
    # A thread starts with no tenant context, so carry the caller's company and user into it.
    # Without this every background run reads the default database and a company's goal never starts.
    tenant, user = tenancy.active(), tenancy.acting_user()
    share = _account_sem(tenant)
    if key:
        with _QUEUE_LOCK:
            _waiting.setdefault(tenant, []).append(key)
    def run():
        if key: _slots[key] = "queued"
        with share:                      # this account's share first, then the deployment's slots
            if key:
                with _QUEUE_LOCK:
                    q = _waiting.get(tenant) or []
                    if key in q: q.remove(key)
            with _sem:
                if key: _slots[key] = "running"
                try:
                    with tenancy.scoped(tenant, user): fn(*a)
                except Exception as e: events.emit("error", message=f"{type(e).__name__}: {e}")
                finally:
                    if key: _slots.pop(key, None)
    threading.Thread(target=run, daemon=True).start()

def board_tasks(rows, stored=None):
    """Task rows as the board has to show them: a done task whose file cannot be fetched reads "file missing".

    The task row is a claim; the file is the evidence. They lived in different places with different lifetimes,
    so the row could say done while the link said "that file is not there". This is the one place the board turns
    a claim into what the owner can actually open."""
    stored = db.stored_artefact_names() if stored is None else stored
    missing = artefacts.missing_in(rows, stored)
    for t in rows:
        if t["id"] in missing:
            t["artefact_missing"] = True
            t["status"] = "file_missing"
    return rows, missing


_PARK = ("هيرجع لوحده", "محفوظ في الطابور", "comes back by itself", "saved in the queue")


def _park_sentence(text):
    """True when a stored report is only a promise to come back later, in either language this office speaks."""
    t = text or ""
    return any(m in t for m in _PARK)


def goal_view(g, missing=()):
    """A goal as the board has to show it: never "done" while a file it promised cannot be fetched."""
    if not g:
        return g
    g = dict(g)
    # A park sentence is a promise with a time in it, not history. Once the goal is no longer queued the promise has
    # either been kept or broken, and repeating it tells the customer to wait for something that already happened -
    # the live board on 19 Dec showed "it comes back around 00:25, there is nothing for you to do" under a goal
    # whose tasks had already run and come back unproven. The rows say what happened, so the rows write the report.
    try:
        row = db.q1("SELECT v FROM meta WHERE k=?", (f"review:{g['id']}",)) or {}
        if row.get("v"): g["review"] = row["v"]          # the reviewer's own text, next to the derived sentence
    except Exception: pass
    if g.get("status") != QUEUED and _park_sentence(g.get("report")):
        rows = db.list_tasks(g["id"])
        if rows:
            g["report"] = orchestrator.board_report(g["id"], rows, arabic=bool(orchestrator.AR.search(g.get("text") or "")))
    # A goal saved by an older build can still be stored as "needs attention" while its only unfinished work is
    # parked on the provider. The badge is read from the same rows the report is, so the two cannot disagree.
    if g.get("status") == "needs_attention" and not missing:
        rows = db.list_tasks(g["id"])
        if rows and orchestrator.goal_status(rows) == "queued":
            g["status"] = QUEUED
    if g.get("status") == "done" and missing:
        g["status"] = "needs_attention"
        g["file_missing"] = len(missing)
    if g.get("status") == QUEUED:
        # The time a queued goal will try again is stored once, in the field the drain compares against the clock.
        # The sentence used to be stored beside it and drifted: one goal read 02:05 in its field and 00:25 in its
        # text, which is two parts of the product disagreeing about the same goal. The text is now derived from the
        # field at read time, so it cannot say anything the drain is not about to do.
        #
        # A goal can now be queued with work already done (the rest parked on the provider). "Nothing has been
        # planned yet" would then be false, so a goal with finished tasks gets the report built from its rows.
        at = orchestrator.resume_at(g["id"])
        rows = db.list_tasks(g["id"])
        # Any planned work means the office has something to say about it: the live board showed a goal with four
        # planned tasks, every one of them parked on the provider, reporting "nothing has been planned yet". The
        # rows are the report; "nothing was planned" is only true when there are no rows.
        if rows:
            ar = bool(orchestrator.AR.search(g.get("text") or ""))
            g["report"] = orchestrator.board_report(g["id"], rows, arabic=ar)
            if at: g["resume_at"] = int(at)
            return g
        if at:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
            ar = bool(orchestrator.AR.search(g.get("text") or ""))
            g["report"] = (f"المكتب مشغول دلوقتي، فمفيش حاجة اتخطّطت لسه. الهدف محفوظ في الطابور وهيرجع لوحده حوالي **{when}**، "
                           "ومش محتاج تعمله حاجة، ومفيش حاجة اتخصمت." if ar else
                           "The office is busy right now, so nothing has been planned yet. This goal is saved in the "
                           f"queue and starts by itself around **{when}**; there is nothing for you to do, and nothing "
                           "was charged.")
            g["resume_at"] = int(at)
    return g


def store_identity():
    """Which database this workspace's rows are actually in, and how much is in it.

    Two questions an operator has to answer without a database client and without seeing a password: is this store
    shared with another product, and how close is it to whatever ends it. The host and the database name answer the
    first; the row and byte counts answer the second. The connection string is never returned.
    """
    from urllib.parse import urlsplit
    url = config.DATABASE_URL or ""
    info = {"backend": "postgres" if url else "sqlite", "host": "", "database": "", "rows": {}, "artefacts": {}}
    if url:
        try: info["host"] = urlsplit(url).hostname or ""
        except Exception: pass
    try: info["database"] = (db.q1("SELECT current_database() AS d") or {}).get("d") or ""
    except Exception as e: info["database"] = f"unreadable ({type(e).__name__})"
    for t in ("employees", "goals", "tasks", "evals", "artefact_files"):
        try: info["rows"][t] = db.q1(f"SELECT COUNT(*) AS n FROM {t}")["n"]
        except Exception: pass
    try:
        r = db.q1("SELECT COALESCE(SUM(bytes),0) AS b FROM artefact_files") or {}
        info["artefacts"] = {"files": info["rows"].get("artefact_files", 0), "bytes": int(r.get("b") or 0)}
    except Exception: pass
    return info


BACKUP_TABLES = ("employees", "goals", "tasks", "evals", "approvals", "schedules", "runs")
BACKUP_CEILING = 60_000_000        # a free instance must not be asked to serialise a database into one reply


def backup_dump(include_files=True):
    """This workspace's own rows as one JSON document, so a dated copy can exist outside the database.

    The store that holds the files has a deletion date on it. A backup is not a fix for that, but it turns a loss
    into a decision: the rows, and the files themselves (base64, the same encoding the store uses), leave here in
    one request. A dump larger than the ceiling says so instead of taking the instance down with it.
    """
    out = {"taken_at": int(time.time()), "workspace": tenancy.active(), "tables": {}}
    size = 0
    for name in BACKUP_TABLES:
        try:
            rows = db.q(f"SELECT * FROM {name}")
            out["tables"][name] = rows
            size += len(json.dumps(rows, default=str))
        except Exception as e:
            out["tables"][name] = {"error": f"{type(e).__name__}: {e}"}
    if include_files:
        try:
            files = db.q("SELECT task_id, name, ctype, bytes, created_at, body FROM artefact_files")
            size += len(json.dumps(files, default=str))
            if size > BACKUP_CEILING:
                out["artefact_files"] = {"omitted": f"{len(files)} files would push this past {BACKUP_CEILING} bytes",
                                         "count": len(files)}
            else:
                out["artefact_files"] = files
        except Exception as e:
            out["artefact_files"] = {"error": f"{type(e).__name__}: {e}"}
    out["bytes"] = size
    return out


def ensure_showcase():
    """The demo board is the product's own evidence, so it must never be missing: a reset, a failed deploy or a
    half-finished seed would leave a visitor looking at an empty office. Rebuilt on read, for the demo tenant
    only, and the reason is printed for the operator instead of being swallowed."""
    if not config.ACCOUNTS: return
    try:
        if tenancy.active() != tenancy.DEMO_TENANT: return
        if db.list_tasks(limit=1): return
        db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
        db.x("DELETE FROM meta WHERE k='showcase_seeded'")
        seed.seed_showcase()
    except Exception as e:
        print("showcase seed failed:", type(e).__name__, e, flush=True)


def state():
    ensure_showcase()
    emps = db.list_employees()
    scores = {r["task_id"]: r["score"] for r in db.q("SELECT task_id, score FROM evals ORDER BY id")}
    tasks = []
    for t in db.list_tasks(limit=60):
        out = t.pop("output", None) or ""
        t["preview"] = re.sub(r"\s+", " ", out)[:240]      # the card only needs a preview; the modal fetches the full text
        t["score"] = scores.get(t["id"])
        tasks.append(t)
    tasks, missing = board_tasks(tasks)
    goals = [goal_view(g, {t["id"] for t in tasks if t["id"] in missing and t.get("goal_id") == g["id"]})
             for g in db.list_goals(10)]
    return {"employees": emps, "tasks": tasks, "goals": goals,
            "approvals": db.list_approvals("pending"), "decided": db.list_decided(20), "schedules": db.list_schedules(), "metrics": evals.metrics(),
            "demo_resets_at": tenancy.demo_resets_at(), "accounts": bool(config.ACCOUNTS), "can_delete": bool(config.ACCOUNTS and tenancy.acting_user()),
            "plan": goal_plan(),
            "slots": {"limit": config.MAX_PARALLEL_GOALS, "goals": dict(_slots),
                      "waiting": _positions(tenancy.active()),
                      "running": sum(1 for v in _slots.values() if v == "running")},
            "mode": {"provider": config.LLM_PROVIDER, "mock": config.LLM_PROVIDER == "mock",
                     "model": __import__("office.llm", fromlist=["serving_model"]).serving_model()}}

def task_detail(tid):
    t = db.get_task(tid)
    if not t: return None
    # The card shows a link to this file. If the bytes are gone, the card says so instead of offering a 404.
    if t.get("artefact"):
        t["artefact_missing"] = not artefacts.exists(tid, t["artefact"])
        t["artefact_share"] = artefacts.share_token(tid, t["artefact"])
        t["artefact_tenant"] = tenancy.active() or ""
    owner = db.get_employee(t["owner_id"]) or {}
    calls = db.q("SELECT a.tool, a.args, a.result_preview, a.ts FROM audit_log a JOIN runs r ON r.id=a.run_id WHERE r.task_id=? ORDER BY a.id", (tid,))
    ev = db.q1("SELECT score, details FROM evals WHERE task_id=? ORDER BY id DESC LIMIT 1", (tid,))
    runs = db.q1("SELECT COUNT(*) n, COALESCE(SUM(steps),0) steps, COALESCE(SUM(input_tokens),0) i, COALESCE(SUM(output_tokens),0) o FROM runs WHERE task_id=?", (tid,))
    return {**t, "owner_name": owner.get("name"), "owner_role": owner.get("role"), "tool_calls": calls, "eval": ev,
            "versions": db.list_versions(tid), "cost_usd": evals.cost(runs["i"], runs["o"]),
            "usage": runs, "seconds": round((t["updated_at"] or 0) - (t["created_at"] or 0), 1)}

def export_goal(g):
    names = {e["id"]: e for e in db.list_employees()}
    tasks, missing = board_tasks(db.list_tasks(g["id"]))
    g = goal_view(g, missing)
    out = [f"# {g['text']}", "", f"Status: {g['status']}", ""]
    if g.get("report"): out += ["## Report to the CEO", "", g["report"], ""]
    for t in tasks:
        o = names.get(t["owner_id"], {})
        out += [f"## {t['title']} ({o.get('name', '?')}, {o.get('role', '?')}) [{t['status']}]", "", t.get("output") or "(no output)", ""]
    return "\n".join(out)

def snippet(text, query, width=90):
    text = re.sub(r"\s+", " ", text or ""); i = text.lower().find(query.lower())
    if i < 0: return text[:width * 2]
    a = max(0, i - width); return ("..." if a else "") + text[a:i + len(query) + width] + ("..." if i + len(query) + width < len(text) else "")

def search(query):
    t, g = db.search_work(query)
    names = {e["id"]: e["name"] for e in db.list_employees()}
    return {"query": query,
            "tasks": [{"id": r["id"], "goal_id": r["goal_id"], "title": r["title"], "owner": names.get(r["owner_id"], "?"), "snippet": snippet(r["output"] or r["title"], query)} for r in t],
            "goals": [{"id": r["id"], "text": r["text"], "snippet": snippet(r["report"] or r["text"], query)} for r in g]}

def export_zip(g):
    names = {e["id"]: e for e in db.list_employees()}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("00-report.md", f"# {g['text']}\n\nStatus: {g['status']}\n\n{g.get('report') or '(no report yet)'}\n")
        for i, t in enumerate(db.list_tasks(g["id"]), 1):
            o = names.get(t["owner_id"], {})
            z.writestr(f"{i:02d}-{re.sub(r'[^a-z0-9]+', '-', t['title'].lower()).strip('-')[:40] or 'task'}.md",
                       f"# {t['title']}\n\nOwner: {o.get('name', '?')} ({o.get('role', '?')})  \nStatus: {t['status']}\n\n{t.get('output') or '(no output)'}\n")
    return buf.getvalue()

def _note_audit_read(tool, rows, handler):
    """Reading the trail is itself an event in the trail. An audit log that does not say who read it cannot
    answer "did someone look at this", which is the half of the question that matters when work leaks."""
    try:
        who = ""
        if config.ACCOUNTS:
            me = accounts().session_user(handler._cookie(config.SESSION_COOKIE))
            who = (me or {}).get("email") or (me or {}).get("id") or ""
        db.log_tool("audit-read", None, tool, {"rows": rows, "by": who or "operator"}, "ok")
    except Exception:
        pass          # a failed note must never fail the read it is describing


class Err(Exception):
    """A refusal with a sentence for the person and, when the refusal is about a state, the facts behind it.

    The reset time travels as a timestamp, not as words, so the browser can render it in the reader's own clock
    instead of parsing a sentence. One owner for the fact; the presentation derives from it."""
    def __init__(self, code, msg, extra=None): self.code, self.msg, self.extra = code, msg, extra or {}

def need(body, key, maxlen=4000):
    v = body.get(key)
    if not isinstance(v, str) or not v.strip(): raise Err(400, f"'{key}' is required")
    return v.strip()[:maxlen]

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items(): self.send_header(k, v)
        if getattr(self, "_guest_cookie", ""):
            secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""
            self.send_header("Set-Cookie", f"{GUEST_COOKIE}={self._guest_cookie}; Path=/; HttpOnly; SameSite=Lax; {secure}")
        self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY"); self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https":
            # Only on TLS responses: the header means nothing over plain HTTP, and sending it locally would pin
            # a developer's browser to https://localhost for a year.
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        self.end_headers()
        if not getattr(self, "_head_only", False): self.wfile.write(data)

    def _token(self):
        """The access token, from a header or the cookie set by GET /?token=...  Never from the URL."""
        tok = (self.headers.get("X-Office-Token") or "").strip()
        if not tok:
            a = self.headers.get("Authorization") or ""
            if a.lower().startswith("bearer "): tok = a[7:].strip()
        if not tok:
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == COOKIE: tok = v.strip(); break
        return tok

    def _auth(self, qs):
        if not config.TOKEN: return True
        return hmac.compare_digest(self._token().encode(), config.TOKEN.encode())

    def _may_clean(self):
        """Who may delete work: a signed-in member, inside the workspace this request is already scoped to, or the
        admin token for the shared demo. The button used to be shown to every customer while the server demanded the
        token, so it always answered 403: a control that cannot work is worse than no control."""
        if config.ACCOUNTS and tenancy.acting_user():
            return True
        return self._admin()

    def _admin(self):
        """Destructive endpoints need a token of their own: a stranger may use the demo, not wipe it."""
        given = (self.headers.get("X-Office-Admin") or "").strip()
        if not config.ADMIN_TOKEN or not given: return False
        return hmac.compare_digest(given.encode(), config.ADMIN_TOKEN.encode())

    def _cookie(self, name):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name: return v.strip()
        return ""

    def _session_cookies(self, token):
        secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""
        csrf = csrf_for(token, config.TOKEN or "office")
        return (f"{config.SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=1209600{secure}, "
                f"{config.CSRF_COOKIE}={csrf}; Path=/; SameSite=Lax; Max-Age=1209600{secure}")

    def _cross_origin(self):
        """A browser page on another site must not be able to drive this API, cookie or not."""
        origin = (self.headers.get("Origin") or "").strip()
        if origin and origin != "null":
            host = urlparse(origin).netloc
            if host and host != (self.headers.get("Host") or ""): return True
        return (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site"

    def _body(self):
        # Refuse an oversized body from its Content-Length, before reading a single byte of it.
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower(): raise Err(411, "length required")
        try: n = int(self.headers.get("Content-Length") or 0)
        except ValueError: raise Err(400, "invalid Content-Length")
        if n < 0: raise Err(400, "invalid Content-Length")
        if n > MAX_BODY: raise Err(413, "body too large")
        raw = self.rfile.read(n) if n > 0 else b"{}"
        try: b = json.loads(raw)
        except ValueError: raise Err(400, "invalid JSON")
        if not isinstance(b, dict): raise Err(400, "JSON object expected")
        return b

    def _route(self, method):
        u = urlparse(self.path); qs = parse_qs(u.query)
        # A file name with a space arrives percent-encoded and urlparse keeps the %20. Matching the raw path
        # meant the file was written and recorded but its link answered "that file is not there".
        p = unquote(u.path)
        if method == "GET" and p == "/favicon.ico":
            ico = b'\x00\x00\x01\x00\x01\x00\x10\x10\x00\x00\x01\x00 \x00h\x04\x00\x00\x16\x00\x00\x00'
            self.send_response(200); self.send_header("Content-Type", "image/x-icon"); self.send_header("Content-Length", str(len(ico))); self.send_header("Cache-Control", "max-age=86400"); self.end_headers(); self.wfile.write(ico)
            return
        if method == "GET" and p == "/verified":
            return self._send(200, (WEB / "verified.html").read_bytes(), "text/html; charset=utf-8")
        if method == "GET" and p in ("/", "/index.html"):
            given = (qs.get("token") or [""])[0]
            if given:
                # One-time bootstrap: swap the token in the URL for a cookie and redirect to a clean URL.
                if config.TOKEN and not hmac.compare_digest(given.encode(), config.TOKEN.encode()): raise Err(401, "unauthorized")
                secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" else ""
                return self._send(302, b"", "text/plain; charset=utf-8",
                                  {"Location": "/", "Set-Cookie": f"{COOKIE}={config.TOKEN}; Path=/; HttpOnly; SameSite=Lax{secure}"})
            page = (WEB / "index.html").read_bytes()
            tok = self._cookie(config.SESSION_COOKIE)
            if config.ACCOUNTS and not (tok and accounts().session_user(tok)):
                page = page.replace(b"<body>", b"<body>" + DEMO_BANNER, 1)
            return self._send(200, page, "text/html; charset=utf-8")
        if p == "/ping":
            # A liveness route a monitor can call: two bytes, no body, no database read, no company data. A sibling
            # service's page is 56 KB, and a keep-warm job pointed at it sent half a megabyte every few minutes
            # until the pinger disabled it. A route that cannot grow is the fix, and it is cheap to have before
            # someone points a monitor at something heavier. Registered before the auth and rate gates on purpose:
            # a health check must not need a key, and must not spend a visitor's allowance.
            return self._send(200, b"ok", "text/plain")
        if not p.startswith("/api/"): raise Err(404, "not found")
        if not rate_ok(self._rate_key(), method, rate_bucket(self.path)): raise Err(429, "too many requests: slow down and try again in a minute")
        if not self._auth(qs): raise Err(401, "unauthorized")
        if method in ("POST", "DELETE") and config.ACCOUNTS:
            tok = self._cookie(config.SESSION_COOKIE)
            if tok and accounts().session_user(tok):
                if (self.headers.get("X-CSRF") or "") != csrf_for(tok, config.TOKEN or "office"):
                    raise Err(403, "missing or wrong CSRF token")
        if method == "GET":
            if p == "/api/health":
                # The check runs here, not at startup: "is it alive" is a question about now. The answer names the
                # database because that is the dependency this endpoint actually verifies.
                down = _db_probe()
                if down: return self._send(503, {"ok": False, "version": version.__version__, "database": down,
                                                 "checked": ["database"],
                                                 "note": "the database is unreachable; the service is up and will answer as soon as it is fixed"})
                # Which commit is actually running. The platform injects this; without it "is the fix live?" was
                # answered by watching a goal fail, which is not an answer.
                commit = (os.getenv("RENDER_GIT_COMMIT") or os.getenv("VERCEL_GIT_COMMIT_SHA")
                          or os.getenv("GIT_COMMIT") or "")
                return self._send(200, {"ok": True, "version": version.__version__, "commit": commit[:12],
                                        "provider": config.LLM_PROVIDER, "employees": len(db.list_employees()),
                                        "database": "ok", "checked": ["database", "employees"]})
            if p == "/api/state": return self._send(200, state())
            if p == "/api/metrics":
                # Behind the session, because every number here is read out of one workspace's own rows: without a
                # session the query ran against the default schema and returned another customer's counts, which
                # also made an operator read "0 calls today" for a workspace that had made 91.
                session_required("the metrics")
                # What the router has spent per provider today is an operator number, not a customer's: it is here so
                # capacity can be read without a database client, and it names no provider anywhere in the UI.
                # The timer that drains the queue and resumes parked tasks is invisible from outside: "it comes back
                # by itself" was promised for an hour tonight while the loop had never run once. These three lines
                # say whether it runs, how many times, and which offices it walks - so the promise is checkable.
                return self._send(200, {**evals.metrics(), "refusals": dict(_REFUSALS),
                                        "accounts": config.ACCOUNTS, "queue_ticks": _QUEUE_TICKS,
                                        "drain_targets": [t or "default" for t in _drain_targets()],
                                        # The drain and the sentence must read the same field. This prints what the
                                        # drain would see right now: the queued goals in THIS office and the exact
                                        # resume time it compares against the clock.
                                        "queued_now": [{"id": g["id"],
                                                        "resume_at": orchestrator.goal_resume_at(g["id"]),
                                                        "now": int(time.time())}
                                                       for g in db.q("SELECT id FROM goals WHERE status='queued' "
                                                                     "ORDER BY created_at LIMIT 3")],
                                        "providers": __import__("office.llm", fromlist=["x"]).provider_report()})
            if p == "/api/workspace/db":
                # Which store this office's rows are in, host and database name only - never the connection string.
                session_required("the store's identity"); return self._send(200, store_identity())
            if p == "/api/workspace/backup":
                # A dated copy of this workspace's rows and files, for as long as the store exists. Read-only.
                session_required("the backup")
                return self._send(200, backup_dump(include_files=(qs.get("files") or ["1"])[0] != "0"))
            if p == "/api/events":
                session_required("the live stream"); return self._sse()
            if p == "/api/chat": return self._send(200, db.history((qs.get("employee_id") or [""])[0], 40))
            if m := re.fullmatch(r"/api/goals/([\w-]+)", p):
                g = db.get_goal(m[1])
                if not g: raise Err(404, "goal not found")
                # Read-time truth: the status and the sentence are derived from the task rows, so a goal whose tasks
                # all finished is done the moment it is read, whatever the last writer left behind.
                try: orchestrator._refresh_goal_report(m[1], force=True); g = db.get_goal(m[1]) or g
                except Exception: pass
                gtasks, gmissing = board_tasks(db.list_tasks(m[1]))
                return self._send(200, {**goal_view(g, gmissing), "tasks": gtasks, "usage": db.usage_summary(m[1])})
            if m := re.fullmatch(r"/api/tasks/([\w-]+)", p):
                d = task_detail(m[1])
                if not d: raise Err(404, "task not found")
                return self._send(200, d)
            if m := re.fullmatch(r"/api/goals/([\w-]+)/export", p):
                g = db.get_goal(m[1])
                if not g: raise Err(404, "goal not found")
                return self._send(200, export_goal(g).encode(), "text/markdown; charset=utf-8", {"Content-Disposition": f'attachment; filename="{m[1]}.md"'})
            if p == "/api/search":
                qq = (qs.get("q") or [""])[0].strip()[:100]
                if len(qq) < 2: raise Err(400, "query must be at least 2 characters")
                return self._send(200, search(qq))
            if m := re.fullmatch(r"/api/goals/([\w-]+)/export\.zip", p):
                g = db.get_goal(m[1])
                if not g: raise Err(404, "goal not found")
                return self._send(200, export_zip(g), "application/zip", {"Content-Disposition": f'attachment; filename="{m[1]}.zip"'})
            if m := re.fullmatch(r"/api/artefacts/([\w-]+)/([^/]+)", p):
                # The lookup runs inside this request's workspace, so an artefact of another office is simply not
                # found here, and the path is built in one place so a name cannot climb out of its task folder.
                k = (qs.get("k") or [""])[0]
                t = (qs.get("t") or [""])[0]
                # The key is the permission: it names the company the file belongs to, so a request with no session
                # knows where to look. Checking the session first is what made a correct key answer "not there".
                if k and t and not tenancy.acting_user():
                    with tenancy.scoped(t):
                        if not artefacts.shared(m[1], m[2], k, t):
                            raise Err(404, "that file is not there")
                        if not db.get_task(m[1]): raise Err(404, "task not found")
                        body, ctype = artefacts.read(m[1], m[2])
                        if body is None: raise Err(404, "that file is not there")
                        return self._send(200, body, ctype,
                                          {"Content-Disposition": disposition(m[2])})
                if not db.get_task(m[1]): raise Err(404, "task not found")
                body, ctype = artefacts.read(m[1], m[2])
                if body is None: raise Err(404, "that file is not there")
                return self._send(200, body, ctype, {"Content-Disposition": disposition(m[2])})
            if m := re.fullmatch(r"/api/meetings/([\w-]+)", p):
                mt = db.get_meeting(m[1])
                if not mt: raise Err(404, "meeting not found")
                return self._send(200, mt)
            if p == "/api/me":
                if not config.ACCOUNTS: raise Err(404, "accounts are off")
                u = accounts().session_user(self._cookie(config.SESSION_COOKIE))
                if not u: raise Err(401, "not signed in")
                m = tenancy.Memberships()
                return self._send(200, {"user": u, "csrf": csrf_for(self._cookie(config.SESSION_COOKIE), config.TOKEN or "office"),
                                        "workspace": tenancy.active(), "role": m.role(u["id"], tenancy.active()),
                                        "workspaces": tenancy.workspaces_for(u["id"])})
            if p == "/api/audit":
                session_required("the audit trail")
                raw = (qs.get("limit") or ["500"])[0]
                rows = db.audit_rows(max(1, min(10000, int(raw) if raw.isdigit() else 500)))
                _note_audit_read("read_audit_log", len(rows), self)
                return self._send(200, {"rows": rows})
            if p == "/api/audit.csv":
                session_required("the audit trail")
                import csv as _csv
                buf = io.StringIO(); w = _csv.writer(buf)
                w.writerow(["time", "employee", "role", "tool", "arguments", "result", "goal", "task", "who"])
                rows = db.audit_rows(10000)
                _note_audit_read("export_audit_csv", len(rows), self)
                for r in rows:
                    w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"])), r["name"] or r["employee_id"],
                                r["role"] or "", r["tool"], r["args"], r["result_preview"], r["goal_id"] or "", r["task_id"] or "",
                                r["user_id"] or ""])
                return self._send(200, buf.getvalue().encode(), "text/csv; charset=utf-8",
                                  {"Content-Disposition": 'attachment; filename="ai-office-audit.csv"'})
            if m := re.fullmatch(r"/api/invites/([\w-]+)", p):
                if not config.ACCOUNTS: raise Err(404, "accounts are off")
                info = tenancy.Memberships().invite_info(m[1])
                if not info: raise Err(404, "that invite is not valid any more")
                return self._send(200, {"tenant_id": info["tenant_id"], "role": info["role"], "name": tenancy.company_name(info["tenant_id"])})
            if p == "/api/company":
                c = company.get()
                if not c.get("owner"): c["owner"] = _account_name()   # whose office this is, from the account
                return self._send(200, c)
            if p == "/api/catalog": return self._send(200, catalog.listing())
            if p == "/api/skills": return self._send(200, skills.catalog())
            if m := re.fullmatch(r"/api/skills/([a-z0-9-]+)", p):
                try: body = skills.load(m[1])
                except ValueError: raise Err(404, "skill not found")
                return self._send(200, {"name": m[1], "description": skills.list_skills().get(m[1], ""), "used_by": skills.used_by(m[1]),
                                         "body": body, "files": skills.list_files(m[1])})
            if p == "/api/approvals": return self._send(200, db.list_approvals())
            raise Err(404, "not found")
        if method == "DELETE":
            if p == "/api/company":
                """Delete the workspace itself. It asks for the workspace id back, because a wrong click here
                cannot be undone and a confirmation that is a button is not a confirmation."""
                if not config.ACCOUNTS: raise Err(403, "accounts are off")
                me = accounts().session_user(self._cookie(config.SESSION_COOKIE))
                if not me: raise Err(401, "sign in first")
                tenant = tenancy.active()
                if tenancy.Memberships().role(me["id"], tenant) != "owner":
                    raise Err(403, "only the owner of this workspace can delete it")
                body = self._body()
                if str(body.get("confirm", "")) != tenant:
                    raise Err(400, "type the workspace id to confirm: " + tenant)
                if tenant == tenancy.DEMO_TENANT: raise Err(403, "the demo workspace cannot be deleted")
                tenancy.Memberships().delete_tenant(tenant)
                return self._send(200, {"deleted": tenant})

            if p == "/api/account":
                """Close your own account: the member's path to what the operator does by hand, so nobody has to ask
                us. The account row, every session of it and every workspace it holds go. Typing the email back is
                the confirmation, because this cannot be undone."""
                if not config.ACCOUNTS: raise Err(404, "accounts are off")
                me = accounts().session_user(self._cookie(config.SESSION_COOKIE))
                if not me: raise Err(401, "sign in first")
                if str(self._body().get("confirm", "")).strip().lower() != me["email"]:
                    raise Err(400, "type your email address to confirm: " + me["email"])
                gone = [t["tenant_id"] for t in tenancy.Memberships().tenants(me["id"])
                        if t["tenant_id"] != tenancy.DEMO_TENANT]
                for t in gone: tenancy.Memberships().delete_tenant(t)
                accounts().delete_user(me["id"])
                print(f"account closed by its owner: {me['id']}, workspaces {gone}", flush=True)
                return self._send(200, {"deleted_user": me["id"], "deleted_workspaces": gone},
                                  headers={"Set-Cookie": f"{config.SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})

            if p == "/api/admin/account":
                """Close an account for a customer who asks us to. Header-only, like the recovery mint: there is no
                email sender yet, so an operator does this on request. The account, every session of it and every
                workspace it holds go, and the operator reads back exactly what was removed."""
                if not config.ADMIN_TOKEN: raise Err(404, "the operator path is off on this deployment")
                if not self._admin(): raise Err(403, "the admin token is required")
                email = str(self._body().get("email", "")).strip().lower()
                user = accounts().find(email)
                if not user: raise Err(404, "no account with that email")
                gone = [t["tenant_id"] for t in tenancy.Memberships().tenants(user["id"])]
                for t in gone: tenancy.Memberships().delete_tenant(t)
                accounts().delete_user(user["id"])
                print(f"admin closed the account for {email}: user {user['id']}, workspaces {gone}", flush=True)
                return self._send(200, {"deleted_user": user["id"], "email": email, "deleted_workspaces": gone})
            if m := re.fullmatch(r"/api/goals/([\w-]+)", p):
                # The lookup runs inside this request's workspace, so an id from another workspace is simply not
                # found here: guessing an id cannot reach across tenants. Who may delete is decided after that.
                if not db.get_goal(m[1]): raise Err(404, "goal not found")
                if not self._may_clean(): raise Err(403, "clean-up is disabled on this demo")
                db.delete_goal(m[1]); return self._send(200, {"deleted": m[1]})
            if m := re.fullmatch(r"/api/tasks/([\w-]+)", p):
                if not db.get_task(m[1]): raise Err(404, "task not found")
                if not self._may_clean(): raise Err(403, "clean-up is disabled on this demo")
                db.delete_task(m[1]); return self._send(200, {"deleted": m[1]})
            raise Err(404, "not found")
        b = self._body()
        if p in ("/api/signup", "/api/signin"):
            if not config.ACCOUNTS: raise Err(404, "accounts are off")
            email, password = str(b.get("email", "")), str(b.get("password", ""))
            ip = self.client_address[0]
            wait = auth_wait(ip, email)
            if wait < 0: raise Err(429, "too many attempts: wait five minutes")
            if wait: time.sleep(wait)
            try:
                if p == "/api/signup":
                    user, code = accounts().create_user(email, password, str(b.get("name", "")))
                    tenancy.Memberships().add(user["id"], tenancy.ensure_company(user, str(b.get("company", ""))), "owner")
                else:
                    user = accounts().authenticate(email, password)
                    if not user: raise Err(401, "email or password is wrong")
                    code = None
            except Err:
                auth_failed(ip, email); raise
            except ValueError as e:
                auth_failed(ip, email); raise Err(400, str(e))
            auth_cleared(ip, email)
            token = accounts().new_session(user["id"])
            return self._send(201 if p == "/api/signup" else 200, {"user": user, "recovery_code": code},
                              headers={"Set-Cookie": self._session_cookies(token)})
        if p == "/api/recover":
            """Back in with a recovery code. There is no email sender yet, so the code is the only way back for
            someone who forgot their password, and it is single use: it sets the new password and is replaced."""
            if not config.ACCOUNTS: raise Err(404, "accounts are off")
            email, code, new = str(b.get("email", "")), str(b.get("code", "")), str(b.get("new", ""))
            ip = self.client_address[0]
            wait = auth_wait(ip, email)
            if wait < 0: raise Err(429, "too many attempts: wait five minutes")
            if wait: time.sleep(wait)
            try:
                fresh = accounts().use_recovery_code(email, code, new)
                user = accounts().authenticate(email, new)
            except ValueError as e:
                auth_failed(ip, email); raise Err(400, str(e))
            if not user: raise Err(401, "that account could not be signed in: ask for a new recovery code")
            auth_cleared(ip, email)
            token = accounts().new_session(user["id"])
            return self._send(200, {"user": user, "recovery_code": fresh}, headers={"Set-Cookie": self._session_cookies(token)})
        if p == "/api/admin/recovery":
            """The operator path, for hand-sold customers: mint a fresh one-time code and read it to the person.
            It needs the deployment's admin token, and it never sets a password on anyone's behalf."""
            if not config.ADMIN_TOKEN: raise Err(404, "the operator path is off on this deployment")
            if not self._admin(): raise Err(403, "the admin token is required")
            email = str(b.get("email", "")).strip().lower()
            try:
                code = accounts().admin_new_recovery(email)
            except ValueError as e: raise Err(404, str(e))
            print(f"admin recovery code minted for {email} at {time.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)
            return self._send(200, {"email": email, "recovery_code": code,
                                    "note": "single use: the customer sets their own password with it, and it is replaced when they do"})
        if p == "/api/admin/plan":
            """Switch one workspace on, by hand. The first customer pays by Instapay and we flip this: there is no
            payment code behind it, and the response says exactly which workspaces changed and to what."""
            if not config.ADMIN_TOKEN: raise Err(404, "the operator path is off on this deployment")
            if not self._admin(): raise Err(403, "the admin token is required")
            email = str(b.get("email", "")).strip().lower()
            plan = str(b.get("plan", "")).strip().lower()
            user = accounts().find(email)
            if not user: raise Err(404, "no account with that email")
            held = [t["tenant_id"] for t in tenancy.Memberships().tenants(user["id"])]
            if not held: raise Err(404, "that account holds no workspace")
            try:
                for t in held: tenancy.Memberships().set_plan(t, plan)
            except ValueError as e: raise Err(400, str(e))
            print(f"admin set plan {plan} for {email}: workspaces {held}", flush=True)
            return self._send(200, {"email": email, "plan": plan, "workspaces": held})
        if m := re.fullmatch(r"/api/workspaces/([\w-]+)/invites", p):
            if not config.ACCOUNTS: raise Err(404, "accounts are off")
            role = tenancy.Memberships().role(tenancy.acting_user(), m[1])
            if role not in ("owner", "admin"): raise Err(403, "only an owner or admin can invite someone")
            try:
                inv = tenancy.Memberships().invite(m[1], str(b.get("email", ""))[:200],
                                                   str(b.get("role", "member")), created_by=tenancy.acting_user())
            except ValueError as e: raise Err(400, str(e))
            return self._send(201, {**inv, "url": f"/verified?invite={inv['token']}"})
        if m := re.fullmatch(r"/api/invites/([\w-]+)/accept", p):
            if not config.ACCOUNTS: raise Err(404, "accounts are off")
            me = accounts().session_user(self._cookie(config.SESSION_COOKIE))
            if not me: raise Err(401, "sign in first")
            try: joined = tenancy.Memberships().accept(m[1], me["id"], me.get("email", ""))
            except ValueError as e: raise Err(409, str(e))
            return self._send(200, {"joined": joined})
        if p == "/api/password":
            if not config.ACCOUNTS: raise Err(404, "accounts are off")
            me = accounts().session_user(self._cookie(config.SESSION_COOKIE))
            if not me: raise Err(401, "sign in first")
            try:
                accounts().change_password(me["id"], str(b.get("current", "")), str(b.get("new", "")),
                                           keep_token=self._cookie(config.SESSION_COOKIE))
            except ValueError as e: raise Err(400, str(e))
            events.emit("password_changed", user_id=me["id"])
            return self._send(200, {"ok": True, "note": "every other session of this account was signed out"})
        if p == "/api/signout":
            tok = self._cookie(config.SESSION_COOKIE)
            if tok: accounts().revoke(tok)
            return self._send(200, {"ok": True}, headers={"Set-Cookie": f"{config.SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})
        if p == "/api/reset":
            """Two independent axes: the work, and the people. Clearing one keeps the other, and both are
            scoped to the caller's own company, so a reset can never reach another company's data."""
            if config.ACCOUNTS:
                me = accounts().session_user(self._cookie(config.SESSION_COOKIE))
                if not me: raise Err(401, "sign in first")
                if tenancy.Memberships().role(me["id"], tenancy.active()) != "owner":
                    raise Err(403, "only the owner of this workspace can reset it")
            elif not self._admin():
                raise Err(403, "clean-up is disabled on this demo")
            people = bool(b.get("employees")); data = bool(b.get("data"))
            if not (people or data):
                if config.ACCOUNTS: raise Err(400, "say what to clear: employees, data, or both")
                data = True        # single-tenant operator clean-up keeps its old meaning: clear the work
            if data: db.reset_work()
            if people: db.reset_team()
            events.emit("reset", at=time.time(), employees=people, data=data)
            return self._send(200, {"ok": True, "cleared": {"employees": people, "data": data}})

        if not free_post(p):
            spend_throttled(self.client_address[0], tenancy.acting_user())   # default closed: any other POST may spend the model
        if p == "/api/goals":
            if config.ACCOUNTS and not tenancy.acting_user() and tenancy.is_guest(tenancy.active()):
                # An anonymous visitor is read-only, and this is the decision rather than a limit: a visitor is
                # anyone on the internet, so "one goal per visitor" is a quota a script drains in a minute and the
                # demo is empty when the person who matters arrives. They see a real goal that already ran, with
                # its tasks, files and report; a signed-up account gets a live goal of its own.
                raise Err(401, "sign in to start work: the open demo is read-only. You are looking at a real goal "
                               "that already ran - create an account and give the office one of your own.")
            text = need(b, "text", 2000)
            # Honest degradation, at the moment of submit. When every leg is closed by its own day the office cannot
            # serve this goal, and taking it anyway parks the work until midnight - a queue that silently holds a
            # person's work for eleven hours looks like the product and is not. The person is told now, in their own
            # language, and nothing is created.
            if not _legs_open():
                raise Err(503, _closed_text(text))
            try:
                plan_throttled()      # the plan's pace, before a goal row exists
            except Err as e:
                # At the limit the work is kept, not thrown away: the goal waits for the reset and the page says so.
                if e.code != 429: raise
                gid = queue_goal(text, e.msg)
                return self._send(202, {"goal_id": gid, "status": QUEUED,
                                        "message": e.msg + " This goal is queued and will run then, so nothing is lost."})
            gid = db.create_goal(text)
            # The rules decide the obvious cases for free, so a refusal or a clarifying question is answered here
            # and now, in the response the person who typed the goal is waiting on. Sending it into the queue and
            # letting the row turn red a minute later is how a product refuses someone without telling them.
            verdict = intent.rule_verdict(text)
            if verdict["kind"] in ("refuse", "clarify"):
                status = {"refuse": "refused", "clarify": "needs_clarification"}[verdict["kind"]]
                db.update_goal(gid, status, verdict["message"])
                gm = db.employee_by_role("General Manager")
                events.emit("report", goal_id=gid, text=verdict["message"], **({"agent_id": gm["id"]} if gm else {}))
                return self._send(200, {"goal_id": gid, "status": status, "message": verdict["message"]})
            spawn(orchestrator.run_goal, text, get_llm(), gid, key=gid); return self._send(202, {"goal_id": gid})
        if p == "/api/skills":
            name, desc, body = need(b, "name", 41), need(b, "description", 200), need(b, "body", 20000)
            try: skills.write_skill(name, desc, body)
            except ValueError as e: raise Err(409 if "exists" in str(e) else 400, str(e))
            events.emit("skill_created", name=name)
            return self._send(201, {"name": name})
        if p == "/api/company":
            try: return self._send(200, company.save(str(b.get("name", "")), str(b.get("type", "")),
                                                    str(b.get("owner", "")).strip() or _account_name()))
            except ValueError as e: raise Err(400, str(e))
        if p == "/api/company/team":
            try: return self._send(202, {"requested": [a["summary"] for a in company.request_team()]})
            except ValueError as e: raise Err(409, str(e))
        if p == "/api/hire/jd":
            """Compile any job description into an employee card, without creating anything.

            A customer pastes the JD they already have; the office says what the employee would do, with which
            tools and which skills, and which parts of that came from their own words."""
            try: return self._send(200, _fit_skills(jdc.compile_jd(need(b, "jd", 12000))))
            except ValueError as e: raise Err(400, str(e))
        if p == "/api/hire/jd/commit":
            """Hire the compiled employee. It goes through the same approval as any hire: nothing exists until the
            CEO approves, so a compiled role cannot slip into the office unreviewed."""
            try: spec = _fit_skills(jdc.compile_jd(need(b, "jd", 12000)))
            except ValueError as e: raise Err(400, str(e))
            payload = {"name": spec["name"], "role": spec["role"], "job_description": spec["job_description"],
                       "tools": spec["tools"], "skills": spec["skills"]}
            try: toolset.validate_new_employee(payload)
            except ValueError as e: raise Err(409, str(e))
            hr = db.employee_by_role("HR Manager")
            ap = approvals.request("create_employee", f"Hire {payload['name']} as {payload['role']}", payload,
                                   hr["id"] if hr else "ceo")
            return self._send(202, {"approval": ap, "spec": spec})
        if p == "/api/catalog/hire":
            try: return self._send(202, catalog.request_hire(need(b, "key", 60)))
            except LookupError as e: raise Err(404, str(e))
            except ValueError as e: raise Err(409, str(e))
        if p == "/api/chat":
            eid = need(b, "employee_id", 60)
            if not db.get_employee(eid): raise Err(404, "employee not found")
            res = agents.chat(eid, need(b, "text"), get_llm())
            if res.goal_id and any(t["status"] == "backlog" for t in db.list_tasks(res.goal_id)):
                # A chat reply is free to read; starting the work it proposes is what the plan limits.
                st = goal_plan()
                if st["goals_per_day"] and st["goals_today"] > st["goals_per_day"]:
                    db.update_goal(res.goal_id, "refused",
                                   f"the hosted plan is {st['goals_per_day']} goal a day and this office has already "
                                   f"started {st['goals_today'] - 1} today, so this was not started.")
                else: spawn(orchestrator.execute_goal, res.goal_id, get_llm())
            return self._send(200, {"reply": res.text, "status": res.status, "goal_id": res.goal_id})
        if p == "/api/meetings":
            parts = b.get("participants")
            if not isinstance(parts, list) or len(parts) < 1 or not all(isinstance(x, str) for x in parts): raise Err(400, "participants: list of employee ids")
            if any(not db.get_employee(x) for x in parts): raise Err(404, "unknown participant")
            topic = need(b, "topic", 300); mid = db.create_meeting(topic, parts)
            spawn(meetings.run_meeting, topic, parts, get_llm(), 2, True, mid); return self._send(202, {"meeting_id": mid})
        if m := re.fullmatch(r"/api/tasks/([\w-]+)/(revise|retry)", p):
            t = db.get_task(m[1])
            if not t: raise Err(404, "task not found")
            # "already running" is only true if a runner exists in this process. A task left in_progress by a
            # restart has no runner, and refusing with 409 is the app lying to itself at the customer's expense:
            # they cannot even ask for the work again.
            if t["status"] == "in_progress" and t["id"] in _slots: raise Err(409, "task is already running")
            fb = need(b, "feedback", 1500) if m[2] == "revise" else ""
            spawn(orchestrator.revise_task, m[1], get_llm(), fb); return self._send(202, {"started": True})
        if m := re.fullmatch(r"/api/approvals/([\w-]+)/(approve|reject)", p):
            if config.ACCOUNTS:
                a0 = db.get_approval(m[1])
                if a0 and not tenancy.Memberships().can_approve(tenancy.acting_user(), tenancy.active(), a0.get("requested_by_user")):
                    raise Err(403, "your role in this workspace cannot approve that request")
            try: a = approvals.approve(m[1]) if m[2] == "approve" else approvals.reject(m[1], str(b.get("reason", ""))[:300])
            except ValueError as e: raise Err(409, str(e))
            return self._send(200, a)
        if m := re.fullmatch(r"/api/schedules/([\w-]+)/(toggle|run)", p):
            s = next((s for s in db.list_schedules() if s["id"] == m[1]), None)
            if not s: raise Err(404, "schedule not found")
            if m[2] == "toggle": db.update("schedules", s["id"], enabled=0 if s["enabled"] else 1); return self._send(200, {"enabled": not s["enabled"]})
            spawn(scheduler.run_schedule, s, get_llm()); return self._send(202, {"started": True})
        raise Err(404, "not found")

    def _sse(self):
        q = queue.Queue(maxsize=500); push = lambda ev: q.put_nowait(ev) if not q.full() else None
        scope = events.ANY if not config.ACCOUNTS else tenancy.active()
        events.subscribe(push, scope)      # one company's stream, never the whole process's
        try:
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Frame-Options", "DENY"); self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.end_headers()
            for ev in events.recent(scope)[-50:]: self.wfile.write(f"data: {json.dumps(ev, default=str)}\n\n".encode())
            self.wfile.write(b'data: {"type": "replay_done"}\n\n'); self.wfile.flush()
            while True:
                try: self.wfile.write(f"data: {json.dumps(q.get(timeout=15), default=str)}\n\n".encode())
                except queue.Empty: self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError): pass
        finally: events.unsubscribe(push)

    def _rate_key(self):
        """Who the pace is counted against: the session if there is one, the visitor's own copy, and only a
        request that has neither is counted by address."""
        return self._cookie(config.SESSION_COOKIE) or self._cookie(GUEST_COOKIE) or ("ip:" + self.client_address[0])

    @contextlib.contextmanager
    def _workspace(self):
        """Who is acting, and which company's data this request touches. One place, so no route can forget."""
        if not config.ACCOUNTS:
            with tenancy.scoped(None, None):
                reconcile_stale_work()
                yield
            return
        tok = self._cookie(config.SESSION_COOKIE)
        u = accounts().session_user(tok) if tok else None
        self._stale = bool(tok) and not u        # a cookie that names no session: say so, do not downgrade quietly
        requested = (self.headers.get("X-Office-Tenant") or "").strip()
        if not requested:
            requested = (parse_qs(urlparse(self.path).query).get("tenant") or [""])[0]
        try: tenant = tenancy.resolve(u["id"] if u else None, requested)
        except PermissionError as e: raise Err(403, str(e))
        if not u:
            # A visitor with a copy of their own reads and writes in it, so the goal they ran is still on their
            # board when the page reloads. Without a copy they look at the showcase, which nobody writes to.
            g = self._cookie(GUEST_COOKIE)
            if g and tenancy.is_guest(g) and tenancy.store().exists(g):
                tenant = g
            elif not self._stale and wants_own_office(urlparse(self.path).path):
                # A cookie that names no session is not a visitor: that person is told their session ended, so the
                # work they were doing does not silently continue in a stranger's office.
                # Every visitor gets their own copy on their first request, reads included. Two visitors never
                # look at the same board, so one cannot read the goal another typed, and nothing a visitor does
                # can land on the showcase everybody sees.
                tenant = tenancy.new_guest(); self._guest_cookie = tenant
        if not u: tenancy.touch_guest(tenant)      # evidence the copy is in use, so the purge leaves it alone
        with tenancy.scoped(tenant, u["id"] if u else None):
            reconcile_stale_work()
            yield

    def _handle(self, method):
        try:
            if self._cross_origin(): raise Err(403, "cross-origin request refused")
            if DB_DOWN and not self.path.startswith("/api/health"):
                raise Err(503, "the database is unreachable, so nothing can be read or written yet. This is a "
                               "configuration problem on our side, not a problem with your work.")
            with self._workspace():
                self._route(method)
        except Err as e:
            note_refusal(e.code, getattr(self, "path", "?"), self.client_address[0], e.msg)
            hdrs = {"Retry-After": "60"} if e.code == 429 else {}
            msg = e.msg
            if e.code == 401 and getattr(self, "_stale", False):
                msg = "your session has ended. Sign in again."
                hdrs["Set-Cookie"] = f"{config.SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
            self._send(e.code, {"error": msg, **getattr(e, "extra", {})}, headers=hdrs or None)
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception as e:
            # The detail goes to the operator's log, not to the caller: an exception message can carry a path,
            # a query, a provider's reply, or a stack the outside world has no business reading.
            # Route, error and stack in one line: after a week of no 500s in this log, "no 500s" is a fact, not a hope.
            import traceback as _tb
            where = "%s %s" % (getattr(self, "command", "?"), getattr(self, "path", "?"))
            note_refusal(500, getattr(self, "path", "?"), self.client_address[0],
                         where + " | " + "".join(_tb.format_exception(type(e), e, e.__traceback__))[-1500:])
            try: self._send(500, {"error": "something went wrong on our side. It has been logged."})
            except Exception: pass

    def do_HEAD(self):
        # Same headers as GET, no body: uptime monitors and proxies ask with HEAD, and a 501 there reads as
        # "the service is down" when it is not.
        self._head_only = True
        self._handle("GET")

    def _unsupported(self):
        self._send(405, {"error": "method not allowed on this API"}, headers={"Allow": "GET, POST, DELETE, HEAD, OPTIONS"})
    def do_PUT(self): self._unsupported()
    def do_PATCH(self): self._unsupported()
    def do_TRACE(self): self._unsupported()

    def do_GET(self): self._handle("GET")
    def do_POST(self): self._handle("POST")
    def do_DELETE(self): self._handle("DELETE")
    def do_OPTIONS(self):
        # No CORS headers on purpose: this API is same-origin only, so a foreign page cannot preflight it.
        self.send_response(204); self.send_header("Content-Length", "0"); self.end_headers()

_QUEUE_TICKS = 0


def _queue_loop():
    """Start the goals queued while the plan was spent, as soon as the plan allows it.

    Runs at boot as well as on the timer, because a deploy is exactly when a queued goal must not be forgotten."""
    global _QUEUE_TICKS
    while True:
        _QUEUE_TICKS += 1
        try: drain_queue()
        except Exception as e: events.emit("error", message=f"queue drain failed: {type(e).__name__}: {e}"[:300])
        try: resume_all_tenants()
        except Exception as e: events.emit("error", message=f"task resume failed: {type(e).__name__}: {e}"[:300])
        time.sleep(300)


def _demo_reset_loop():
    """The open demo tidies itself up on a schedule, so a visitor never inherits someone else's mess."""
    while True:
        try: tenancy.demo_reset_if_due()
        except Exception: pass
        try: tenancy.purge_guests()      # visitor copies only: the prefix is the whole condition
        except Exception: pass
        time.sleep(300)


DB_DOWN = ""          # set when the database cannot be reached at startup; the process still serves


def _db_probe(tries=1):
    """Ask the database one question and return "" when it answers, or the error when it does not.

    The latch below used to be written once at startup and never read again: a container that started while the
    database was still waking up answered 503 for its whole life, and the page still loaded, so the product looked
    alive and its own health check said it was dead. A check that cannot become true again is not a check."""
    global DB_DOWN
    last = ""
    for i in range(max(1, int(tries))):
        try:
            db.q1("SELECT 1 AS ok")
            DB_DOWN = ""                      # the database answered: whatever the latch said is no longer true
            return ""
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
            if i + 1 < max(1, int(tries)): time.sleep(2 * (i + 1))
    DB_DOWN = last
    return last

def _prepare_showcase():
    """The demo office is the first thing a stranger sees, so it must not open on a setup card. A name and a
    business type are rows, not a model call, and they are set once."""
    try:
        from . import company
        with tenancy.scoped(tenancy.DEMO_TENANT, None):
            if not company.get().get("name"):
                company.save("مكتب تجريبي / Demo office", "services", "Demo")
            seed.seed_showcase()      # the board a visitor sees: four with proof, one without, two missing
    except Exception:
        pass


def make_server(host=None, port=None):
    global _sem, DB_DOWN
    reset_rate()                      # a fresh server starts with a clean request budget
    _sem = threading.BoundedSemaphore(config.MAX_PARALLEL_GOALS)
    try:
        seed.seed()
        if config.ACCOUNTS:
            tenancy.ensure_tenant(tenancy.DEMO_TENANT, seed.seed)
            _prepare_showcase()
    except Exception as e:
        # A wrong connection string must not take the service down: a process that is up and says what is
        # wrong can be fixed by setting one variable, and a crash loop cannot be read at all. Three attempts with a
        # pause, because a serverless database that has been idle takes a few seconds to wake and a single try at
        # boot is what latched this process into 503 on 21 Dec.
        down = _db_probe(tries=3)
        if down:
            print(f"ERROR: the database is unreachable ({down}); the first read to succeed will clear it.", flush=True)
    if config.ACCOUNTS and not DB_DOWN:
        threading.Thread(target=_demo_reset_loop, daemon=True).start()
        threading.Thread(target=_queue_loop, daemon=True).start()
    return ThreadingHTTPServer((host or config.HOST, config.PORT if port is None else port), Handler)

def main():
    srv = make_server()
    if config.LLM_PROVIDER == "mock" and "MOCK_DELAY" not in os.environ: config.MOCK_DELAY = 0.6   # watchable demo pace
    if config.LLM_PROVIDER != "mock" and not config.api_key():
        print("WARNING: no API key set for provider '%s'. Runs will fail; use LLM_PROVIDER=mock for an offline demo." % config.LLM_PROVIDER)
    if not DB_DOWN: scheduler.Scheduler(get_llm).start()
    port = srv.server_address[1]
    print(f"\n  🏢 AI Office running at http://{config.HOST}:{port}")
    print(f"  Provider: {config.LLM_PROVIDER}  |  Model: {config.LLM_MODEL}  |  Auth: {'on' if config.TOKEN else 'off'}")
    if config.LLM_PROVIDER == 'mock': print("  ℹ️  Mock mode: responses are deterministic and fast, prefixed with [mock]")
    print()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass

if __name__ == "__main__": main()



