import json, os, tempfile, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from office import config, events, seed

def fresh():
    from office import server as _srv          # tests are not visitors: clear the limiter and lift its limits
    _srv.reset_goal_rate()
    config.GOALS_PER_HOUR_ANON, config.GOALS_ANON_DAILY, config.GOALS_PER_HOUR_USER = 10000, 10000, 10000
    d = tempfile.mkdtemp()
    config.DB_PATH, config.DATA_DIR, config.SKILLS_DIR = f"{d}/o.db", f"{d}/data", f"{d}/skills"
    # One SQLite file per company lives under TENANTS_DIR, which defaulted to a relative "tenants" in the working
    # directory: every run of a tenant test read the companies an earlier run had left behind, so a test asserting
    # "this company has one goal" found six. A fresh directory per test is what fresh() already promises the rest.
    config.TENANTS_DIR = f"{d}/tenants"
    config.LLM_PROVIDER, config.TOKEN = "mock", ""
    events.clear(); seed.seed(); return d

class FakeAnthropic:
    """Local stand-in for api.anthropic.com. `script` = list of (status, json_body) returned in order."""
    def __init__(self, script):
        self.script, self.requests = list(script), []
        outer = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                code, resp = outer.script.pop(0) if outer.script else (400, {"error": {"message": "script exhausted"}})
                data = json.dumps(resp).encode()
                self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        self.srv = HTTPServer(("127.0.0.1", 0), H); self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
    def close(self): self.srv.shutdown(); self.srv.server_close()

def box():
    with open(config.DATA_DIR + "/mailbox.json") as f: return json.load(f)

class FakeOpenRouter:
    """Local stand-in for openrouter.ai/api/v1: POST /chat/completions (scripted) and GET /models (catalogue)."""
    def __init__(self, script, catalog=None):
        self.script, self.catalog, self.requests = (script if callable(script) else list(script)), catalog or [], []
        outer = self
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _send(self, code, obj):
                d = json.dumps(obj).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
            def do_GET(self):
                outer.requests.append({"path": self.path, "method": "GET"}); self._send(200, {"data": outer.catalog})
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append({"path": self.path, "method": "POST", "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                code, resp = outer.script(body) if callable(outer.script) else (outer.script.pop(0) if outer.script else (400, {"error": {"message": "script exhausted"}}))
                self._send(code, resp)
        self.srv = HTTPServer(("127.0.0.1", 0), H); self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/api/v1"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
    def close(self): self.srv.shutdown(); self.srv.server_close()

def or_msg(text=None, calls=None, finish="stop", pt=10, ct=5):
    m = {"role": "assistant", "content": text}
    if calls: m["tool_calls"] = [{"id": f"call_{i}", "type": "function", "function": {"name": n, "arguments": a if isinstance(a, str) else json.dumps(a)}} for i, (n, a) in enumerate(calls)]
    return (200, {"choices": [{"message": m, "finish_reason": finish}], "usage": {"prompt_tokens": pt, "completion_tokens": ct}})


# The process-wide settings that, if a module forgets to put them back, silently change what every later test means.
_DEFAULTS = {"ACCOUNTS": False, "ADMIN_TOKEN": "", "MOCK_DELAY": 0}


def assert_globals_clean(who=""):
    """Fail with the name of the module that left config changed.

    Call this from tearDownModule() in any module whose tests touch config. A module that leaves ACCOUNTS on turns
    every later API test into a 401: on 13 Dec one UI class did exactly that and the run reported 32 failures and 17
    errors, none of them the real problem. This points at the module that made the mess instead of the ones that
    inherited it.
    """
    dirty = [f"config.{k} is {getattr(config, k)!r}, default {v!r}" for k, v in _DEFAULTS.items() if getattr(config, k, v) != v]
    if dirty:
        raise AssertionError((who or "this module") + " left config changed: " + "; ".join(dirty)
                             + " - put it back in tearDown/tearDownClass, or every later module inherits it")
