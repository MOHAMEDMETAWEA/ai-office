"""Write, restart, read: does the office still have the customer's work after the service restarts?

The product's blocker is that a hosted container's disk is wiped on every redeploy, restart and idle spin-down, so
a saved company disappears. The acceptance test for fixing that is one line long and this module is it: create an
account, run a goal, restart the service, sign in again, and read the company, the goal and its report back.

A restart is not optional. Without one, a write followed by a read proves only that the process still has its own
memory, so the check refuses to give a durability verdict at all and exits 2. Only a run that actually restarted
the service can report that data survived.

Run it against any deployment:

    python -m office.durability --base-url https://ai-office-zi0k.onrender.com --restart-cmd '<command that restarts it>'

Exit codes: 0 the data survived a real restart, 7 it did not, 2 the check could not run (no restart, unreachable,
or a write that never landed).
"""
import argparse, json, secrets, subprocess, sys, time, urllib.error, urllib.request

SURVIVED, LOST, UNRUNNABLE = 0, 7, 2
FINISHED = ("done", "needs_attention", "failed", "refused", "needs_clarification", "answered")


def _call(base, path, method="GET", body=None, cookie=None, csrf=None, timeout=120):
    """One request. Returns (status, json body, Set-Cookie headers); never raises for an HTTP error status."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base.rstrip("/") + path, method=method, data=data)
    req.add_header("Content-Type", "application/json")
    if cookie: req.add_header("Cookie", cookie)
    if csrf: req.add_header("X-CSRF", csrf)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read() or b"{}"
            return r.status, json.loads(raw), (r.headers.get_all("Set-Cookie") or [])
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"{}"), (e.headers.get_all("Set-Cookie") or [])
        except ValueError: return e.code, {}, (e.headers.get_all("Set-Cookie") or [])


def _session(headers):
    """The session cookie out of a Set-Cookie list, in the form the next request wants it."""
    for h in headers or []:
        if h.startswith("office_session="):
            return h.split(";")[0]
    return None


def _goal(base, gid, cookie, call=None):
    status, body, _ = (call or _call)(base, f"/api/goals/{gid}", cookie=cookie)
    return body if status == 200 else {}


def check(base, restart_cmd=None, run_restart=None, wait=0, with_goal=True, goal_text=None,
          goal_timeout=600, poll=5, call=None, sleep=time.sleep):
    """Create an account, a company and a goal, restart, sign in, and read all three back.

    `run_restart` is how the restart actually happens: the shell command by default, or a callable a test can
    supply. Returns a dict with ok, the stage that failed, and what was expected against what was found. It
    answers one question only: is the customer's work still there after the restart."""
    call = call or _call
    stamp = secrets.token_hex(4)
    email, password = f"durability-{stamp}@example.com", "a long password " + stamp
    company = f"Durability {stamp}"
    goal_text = goal_text or f"Write one short paragraph about why {stamp} is a good test name."
    result = {"base": base, "email": email, "company": company, "goal": goal_text}

    status, body, headers = call(base, "/api/signup", "POST",
                                 {"email": email, "password": password, "name": "Durability", "company": company})
    if status != 201:
        return {**result, "ok": False, "stage": "signup", "status": status, "error": body.get("error")}
    cookie = _session(headers)

    status, me, _ = call(base, "/api/me", cookie=cookie)
    if status != 200:
        return {**result, "ok": False, "stage": "me", "status": status, "error": me.get("error")}
    csrf = me.get("csrf")

    status, saved, _ = call(base, "/api/company", "POST",
                            {"name": company, "type": "other", "owner": "Durability"},
                            cookie=cookie, csrf=csrf)
    if status != 200:
        return {**result, "ok": False, "stage": "write_company", "status": status, "error": saved.get("error")}

    before = {}
    if with_goal:
        status, made, _ = call(base, "/api/goals", "POST", {"text": goal_text}, cookie=cookie, csrf=csrf)
        if status != 202:
            return {**result, "ok": False, "stage": "write_goal", "status": status, "error": made.get("error")}
        gid = made.get("goal_id")
        result["goal_id"] = gid
        deadline = time.time() + goal_timeout
        while True:
            before = _goal(base, gid, cookie, call)
            if before.get("status") in FINISHED or time.time() > deadline:
                break
            sleep(poll)
        if before.get("status") not in FINISHED:
            return {**result, "ok": False, "stage": "goal_never_finished",
                    "status": before.get("status"), "error": "the goal did not finish inside the timeout"}
        if not (before.get("report") or "").strip():
            return {**result, "ok": False, "stage": "goal_has_no_report", "status": before.get("status")}
        result["goal_status"] = before.get("status")

    if run_restart is None and not restart_cmd:
        return {**result, "ok": False, "stage": "no_restart", "verdict": "not proven",
                "error": "no restart was performed, so nothing about durability can be concluded"}
    (run_restart or (lambda: subprocess.run(restart_cmd, shell=True, check=True)))()
    if wait:
        sleep(wait)

    status, body, headers = call(base, "/api/signin", "POST", {"email": email, "password": password})
    if status != 200:
        return {**result, "ok": False, "stage": "signin_after_restart", "status": status, "error": body.get("error")}
    cookie = _session(headers)

    status, found, _ = call(base, "/api/company", cookie=cookie)
    if status != 200:
        return {**result, "ok": False, "stage": "read_company_after_restart", "status": status,
                "error": found.get("error")}
    result["company_found"] = found.get("name")

    if with_goal:
        after = _goal(base, gid, cookie, call)
        if not after:
            return {**result, "ok": False, "stage": "read_goal_after_restart", "error": "the goal is gone"}
        result["report_found"] = bool((after.get("report") or "").strip())
        same = (after.get("text") == goal_text
                and after.get("status") == before.get("status")
                and (after.get("report") or "") == (before.get("report") or ""))
        result.update({"stage": "read_after_restart", "ok": found.get("name") == company and same,
                       "expected_company": company, "found_company": found.get("name"),
                       "report_identical": (after.get("report") or "") == (before.get("report") or ""),
                       "goal_identical": after.get("text") == goal_text and after.get("status") == before.get("status")})
        return result

    return {**result, "ok": found.get("name") == company, "stage": "read_after_restart",
            "verdict": "company only, no goal was run",
            "expected_company": company, "found_company": found.get("name")}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Write, restart and read back: does the office keep its data?")
    ap.add_argument("--base-url", required=True, help="the deployment to test, e.g. https://ai-office-zi0k.onrender.com")
    ap.add_argument("--restart-cmd", required=True,
                    help="shell command that restarts the service; without a restart there is no durability verdict")
    ap.add_argument("--wait", type=int, default=0, help="seconds to wait after the restart before signing in again")
    ap.add_argument("--no-goal", action="store_true", help="skip the goal and its report; proves the company only")
    ap.add_argument("--goal-timeout", type=int, default=600, help="seconds to wait for the goal to finish")
    args = ap.parse_args(argv)
    try:
        result = check(args.base_url, args.restart_cmd, wait=args.wait, with_goal=not args.no_goal,
                       goal_timeout=args.goal_timeout)
    except Exception as e:                                    # unreachable, DNS, TLS, a failed restart command
        print(json.dumps({"ok": False, "stage": "unreachable", "error": f"{type(e).__name__}: {e}"}))
        return UNRUNNABLE
    print(json.dumps(result))
    return SURVIVED if result.get("ok") else LOST


if __name__ == "__main__":
    sys.exit(main())
