"""Live probe: does work started before a reset keep running after it?

Not collected by the test runner (no test_ prefix, and it needs the live service and its database). Run it by hand:

    DATABASE_URL=postgres://... python3 tests/live_reset_probe.py

It creates its own account, starts a goal, resets mid-run, then samples the counters for 48s and prints each one
with a timestamp. The point of the probe is the timing, so it prints what it saw rather than asserting a verdict.

It cleans up after itself. Before it creates anything it checks that it can reach the database, because an account
it cannot delete is debris in a production database. Teardown runs from a finally block, so a failed or interrupted
probe still drops its account and its tenant schema. The account is marked as a test in the two places it can be:
the email starts with zz-test- and the company name starts with zz-test. The schema name is a hash of the tenant,
so it cannot carry the marker itself.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("AI_OFFICE_BASE", "https://ai-office-zi0k.onrender.com")
URL = os.environ.get("DATABASE_URL", "").strip()


def connect():
    import psycopg2
    return psycopg2.connect(URL, connect_timeout=15)


class Session:
    def __init__(self):
        import http.cookiejar
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = ""

    def req(self, path, method="GET", body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(BASE + path, data=data, method=method)
        if data:
            r.add_header("content-type", "application/json")
        if self.csrf:
            r.add_header("X-CSRF", self.csrf)
        try:
            with self.op.open(r, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode() or "{}")
            except Exception:
                return e.code, {}


def drop_account(email):
    """Drop the account, its sessions, its memberships and its tenant schema. Returns the counts it removed."""
    conn = connect()
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("select id, (select tenant_id from public.memberships m where m.user_id = u.id) "
                "from public.users u where email = %s", (email,))
    row = cur.fetchone()
    if not row:
        conn.close()
        return {"users": 0, "note": "no such account"}
    uid, tenant = row
    counts = {}
    for table in ("sessions", "memberships"):
        cur.execute(f"select count(*) from public.{table} where user_id = %s", (uid,))
        counts[table] = cur.fetchone()[0]
    cur.execute("delete from public.sessions where user_id = %s", (uid,))
    cur.execute("delete from public.memberships where user_id = %s", (uid,))
    cur.execute("delete from public.users where id = %s", (uid,))
    counts["users"] = cur.rowcount
    if tenant:
        cur.execute("select count(*) from information_schema.tables where table_schema = %s", ("tenant_" + tenant,))
        counts["schema_tables"] = cur.fetchone()[0]
        cur.execute(f'drop schema if exists "tenant_{tenant}" cascade')
        counts["schema_dropped"] = 1
    conn.close()
    return counts


def main():
    if not URL:
        print("DATABASE_URL is not set. This probe creates an account, so it will not start without a way to "
              "delete it. Nothing was created.", file=sys.stderr)
        return 2
    try:
        connect().close()
    except Exception as e:
        print(f"cannot reach the database ({e.__class__.__name__}: {e}). Nothing was created.", file=sys.stderr)
        return 2

    stamp = time.strftime("%H%M%S")
    email = f"zz-test-orphan-{stamp}@example.com"
    pw = f"zz-test proof {stamp}"
    s = Session()
    t0 = time.time()

    def log(*a):
        print(f"{time.time() - t0:6.1f}s", *a, flush=True)

    def snap():
        _, stt = s.req("/api/state")
        _, mm = s.req("/api/metrics")
        return dict(goals=len(stt.get("goals", [])), tasks=len(stt.get("tasks", [])),
                    tok=(mm.get("input_tokens") or 0) + (mm.get("output_tokens") or 0),
                    llm=mm.get("llm_calls_today"))

    try:
        s.req("/api/signup", "POST", {"email": email, "password": pw, "name": "zz-test",
                                      "company": f"zz-test Orphan Co {stamp}"})
        _, me = s.req("/api/me")
        s.csrf = me.get("csrf", "")
        log("account", email, "workspace", me.get("workspace"))
        st, body = s.req("/api/goals", "POST",
                         {"text": "Write a three-line welcome message for a new coffee subscription customer"})
        log("goal", st, json.dumps(body)[:80])
        started = False
        while time.time() - t0 < 45:
            time.sleep(3)
            x = snap()
            if x["tasks"] or x["tok"]:
                log(f"WORK STARTED at +{time.time() - t0:.1f}s", json.dumps(x))
                started = True
                break
        if not started:
            log("no work observed within 45s, last", json.dumps(snap()))
        st, r = s.req("/api/reset", "POST", {"data": True})
        log(f"RESET at +{time.time() - t0:.1f}s", st, json.dumps(r)[:90])
        for i in range(1, 7):
            time.sleep(8)
            log(f"after reset +{i * 8}s", json.dumps(snap()))
    finally:
        try:
            counts = drop_account(email)
        except Exception as e:
            print(f"TEARDOWN FAILED for {email} ({e.__class__.__name__}: {e}). "
                  f"Delete it by hand before you leave.", file=sys.stderr)
            return 1
        log("TEARDOWN removed", json.dumps(counts), "for", email)
    return 0


if __name__ == "__main__":
    sys.exit(main())
