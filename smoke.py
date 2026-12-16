"""Smoke test for a running office. Real requests against the endpoints a change touched, not unit tests.

    python3 smoke.py https://ai-office-zi0k.onrender.com

Exit code 0 means every check answered what it must. Anything else is a deploy that must not take traffic.
"""
import json, sys, urllib.request, urllib.error

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
fails = []


def call(path, method="GET", body=None, cookie=None, expect=200):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if cookie: r.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def check(name, path, must=None, **kw):
    code, body, hdrs = call(path, **kw)
    try: j = json.loads(body)
    except Exception: j = None
    ok = code == kw.get("expect", 200) and (must is None or (isinstance(j, dict) and all(k in j for k in must)))
    print(("PASS " if ok else "FAIL ") + f"{name} [{code}]")
    if not ok:
        fails.append(f"{name}: {code} {str(body)[:200]}")


check("health", "/api/health", ["ok", "version"])
check("state", "/api/state", ["tasks", "employees"])
check("company", "/api/company")
check("catalog", "/api/catalog")
check("skills", "/api/skills")
check("page", "/")

print(("SMOKE OK" if not fails else "SMOKE FAILED: " + " | ".join(fails)))
sys.exit(1 if fails else 0)
