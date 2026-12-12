"""The fence around the HTTP surface: token handling, cross-origin refusal, security headers,
body limits before the body is read, and the per-IP request budget."""
import http.client, json, threading, unittest
from office import config, server
from tests.helpers import fresh


class Base(unittest.TestCase):
    token = ""

    def setUp(self):
        # These tests lower the request budget on purpose. Save the originals: config is module state
        # shared by every file in the process, so leaving a budget of 1 behind breaks whatever runs next.
        self._limits = (config.RATE_LIMIT_POST, config.RATE_LIMIT_GET)
        fresh(); config.TOKEN = self.token; server.reset_rate()
        config.RATE_LIMIT_POST, config.RATE_LIMIT_GET = 60, 1800
        self.srv = server.make_server("127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); config.TOKEN = ""; server.reset_rate()
        config.RATE_LIMIT_POST, config.RATE_LIMIT_GET = self._limits

    def call(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        data = raw if raw is not None else (json.dumps(body) if body is not None else None)
        c.request(method, path, data, {"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse(); b = r.read(); c.close()
        return r, b


class Headers(Base):
    def test_no_wildcard_cors_and_framing_headers(self):
        r, _ = self.call("GET", "/api/health")
        self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        self.assertIn("frame-ancestors", r.getheader("Content-Security-Policy") or "")

    def test_page_is_framed_out_too(self):
        r, body = self.call("GET", "/")
        self.assertEqual(r.status, 200); self.assertIn(b"AI Office", body)
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")

    def test_preflight_grants_no_cors(self):
        r, _ = self.call("OPTIONS", "/api/goals", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
        self.assertEqual(r.status, 204); self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))


class CrossOrigin(Base):
    def test_foreign_origin_is_refused(self):
        r, b = self.call("POST", "/api/goals", {"text": "hello"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status, 403); self.assertIn(b"cross-origin", b)
        r, b = self.call("GET", "/api/state", headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status, 403)

    def test_same_origin_and_no_origin_still_work(self):
        host = f"127.0.0.1:{self.port}"
        self.assertEqual(self.call("GET", "/api/state", headers={"Origin": f"http://{host}"})[0].status, 200)
        self.assertEqual(self.call("GET", "/api/state")[0].status, 200)

    def test_sec_fetch_site_cross_site_is_refused(self):
        self.assertEqual(self.call("GET", "/api/state", headers={"Sec-Fetch-Site": "cross-site"})[0].status, 403)


class TokenBootstrap(Base):
    token = "s3cret-token"

    def test_url_token_becomes_a_cookie_and_redirects_away(self):
        r, _ = self.call("GET", "/?token=s3cret-token")
        self.assertEqual(r.status, 302); self.assertEqual(r.getheader("Location"), "/")
        cookie = r.getheader("Set-Cookie") or ""
        self.assertIn("office_token=s3cret-token", cookie); self.assertIn("HttpOnly", cookie); self.assertIn("SameSite=Lax", cookie)

    def test_bad_url_token_is_refused(self):
        self.assertEqual(self.call("GET", "/?token=nope")[0].status, 401)

    def test_api_needs_the_cookie_or_a_header(self):
        self.assertEqual(self.call("GET", "/api/state")[0].status, 401)
        self.assertEqual(self.call("GET", "/api/state", headers={"Cookie": "office_token=s3cret-token"})[0].status, 200)
        self.assertEqual(self.call("GET", "/api/state", headers={"X-Office-Token": "s3cret-token"})[0].status, 200)


class BodyLimits(Base):
    def test_oversized_body_is_refused_from_its_length(self):
        r, b = self.call("POST", "/api/goals", raw="x" * 70000)
        self.assertEqual(r.status, 413)
        self.assertEqual(self.call("GET", "/api/health")[0].status, 200)      # server is still healthy

    def test_chunked_body_is_refused(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.putrequest("POST", "/api/goals")
        c.putheader("Transfer-Encoding", "chunked"); c.putheader("Content-Type", "application/json"); c.endheaders()
        c.send(b"7\r\n{\"text\"\r\n0\r\n\r\n")
        r = c.getresponse(); r.read(); c.close()
        self.assertEqual(r.status, 411)


class RateLimit(Base):
    def test_post_budget_is_enforced_per_ip(self):
        config.RATE_LIMIT_POST = 3
        codes = [self.call("POST", "/api/goals", {"text": f"goal {i}"})[0].status for i in range(5)]
        self.assertEqual(codes[:3], [202, 202, 202])
        self.assertEqual(codes[3:], [429, 429])
        r, _ = self.call("POST", "/api/goals", {"text": "one more"})
        self.assertEqual(r.status, 429); self.assertEqual(r.getheader("Retry-After"), "60")
        self.assertEqual(self.call("GET", "/api/health")[0].status, 200)       # GET budget is separate

    def test_reading_state_is_not_limited_at_the_post_budget(self):
        config.RATE_LIMIT_POST = 1
        self.call("POST", "/api/goals", {"text": "goal"})
        for _ in range(5): self.assertEqual(self.call("GET", "/api/state")[0].status, 200)

    def test_limit_can_be_switched_off(self):
        config.RATE_LIMIT_POST = 0
        for i in range(8): self.assertEqual(self.call("POST", "/api/skills", {"name": f"skill-{i}", "description": "d", "body": "# T\n" + "x" * 40})[0].status, 201)


if __name__ == "__main__": unittest.main()
