"""The HTTP side of identity: cookies, CSRF, throttling, and the duplicate-email answer."""
import http.client, json, threading, unittest
from office import config, server
from tests.helpers import fresh

class AuthApi(unittest.TestCase):
    def setUp(self):
        fresh(); config.ACCOUNTS = True; config.ACCOUNTS_DB = config.DB_PATH.replace(".db", "-accounts.db")
        server.reset_rate(); server._AUTH_TRIES.clear()
        if server._accounts is not None: server._accounts = None
        self.srv = server.make_server("127.0.0.1", 0); self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); config.ACCOUNTS = False; server._AUTH_TRIES.clear()

    def call(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request(method, path, json.dumps(body) if body is not None else None,
                  {"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse(); b = r.read(); c.close()
        try: return r, json.loads(b) if b else {}
        except ValueError: return r, b

    def test_signup_sets_httponly_cookies_and_me_reads_the_session(self):
        r, b = self.call("POST", "/api/signup", {"email": "Sam@Example.com", "password": "a long password"})
        self.assertEqual(r.status, 201); self.assertEqual(b["user"]["email"], "sam@example.com")
        self.assertTrue(b["recovery_code"])
        cookies = r.getheader("Set-Cookie") or ""
        self.assertIn("office_session=", cookies); self.assertIn("HttpOnly", cookies); self.assertIn("SameSite=Lax", cookies)
        session = cookies.split("office_session=")[1].split(";")[0]
        r, me = self.call("GET", "/api/me", headers={"Cookie": f"office_session={session}"})
        self.assertEqual(r.status, 200); self.assertEqual(me["user"]["email"], "sam@example.com")
        self.assertTrue(me["csrf"])
        self.assertEqual(self.call("GET", "/api/me")[0].status, 401)

    def test_a_cookie_session_cannot_change_state_without_the_csrf_header(self):
        r, _ = self.call("POST", "/api/signup", {"email": "c@example.com", "password": "a long password"})
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        self.assertEqual(self.call("POST", "/api/goals", {"text": "x"}, cookie)[0].status, 403)
        self.assertEqual(self.call("DELETE", "/api/goals/nope", None, cookie)[0].status, 403)
        r, me = self.call("GET", "/api/me", headers=cookie)
        ok = {"Cookie": f"office_session={session}", "X-CSRF": me["csrf"]}
        self.assertEqual(self.call("POST", "/api/goals", {"text": "Launch a coffee brand"}, ok)[0].status, 202)

    def test_the_duplicate_email_answer_is_plain(self):
        self.call("POST", "/api/signup", {"email": "d@example.com", "password": "a long password"})
        r, b = self.call("POST", "/api/signup", {"email": "D@Example.com", "password": "another password"})
        self.assertEqual(r.status, 400); self.assertIn("already exists", b["error"])

    def test_sign_in_and_sign_out(self):
        self.call("POST", "/api/signup", {"email": "e@example.com", "password": "a long password"})
        r, b = self.call("POST", "/api/signin", {"email": "e@example.com", "password": "a long password"})
        self.assertEqual(r.status, 200)
        self.assertEqual(self.call("POST", "/api/signin", {"email": "e@example.com", "password": "wrong password"})[0].status, 401)
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        csrf = self.call("GET", "/api/me", headers=cookie)[1]["csrf"]
        self.assertEqual(self.call("POST", "/api/signout", None, dict(cookie, **{"X-CSRF": "wrong"}))[0].status, 403)
        self.assertEqual(self.call("POST", "/api/signout", None, dict(cookie, **{"X-CSRF": csrf}))[0].status, 200)
        self.assertEqual(self.call("GET", "/api/me", headers=cookie)[0].status, 401)

    def test_ten_guesses_then_a_lockout(self):
        self.call("POST", "/api/signup", {"email": "f@example.com", "password": "a long password"})
        codes = [self.call("POST", "/api/signin", {"email": "f@example.com", "password": "nope nope nope"})[0].status for _ in range(12)]
        self.assertIn(401, codes[:10])
        self.assertEqual(codes[-1], 429)

    def test_a_signed_up_users_goal_actually_starts_and_finishes(self):
        """Accounts on: the background run must carry the caller's company, or the goal sits in planning forever."""
        import time
        r, _ = self.call("POST", "/api/signup", {"email": "h@example.com", "password": "a long password"})
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        csrf = self.call("GET", "/api/me", headers=cookie)[1]["csrf"]
        r, b = self.call("POST", "/api/goals", {"text": "Name one colour for a calm office wall."}, dict(cookie, **{"X-CSRF": csrf}))
        self.assertEqual(r.status, 202)
        gid = b["goal_id"]
        status = "planning"
        for _ in range(60):
            state = self.call("GET", "/api/state", headers=cookie)[1]
            goal = next(g for g in state["goals"] if g["id"] == gid)
            status = goal["status"]
            if status != "planning": break
            time.sleep(0.25)
        self.assertNotEqual(status, "planning", "the goal never left planning: the background run lost its company")
        self.assertTrue(any(t["goal_id"] == gid for t in self.call("GET", "/api/state", headers=cookie)[1]["tasks"]))

    def test_a_visitor_cannot_drain_the_demo(self):
        """The open front door stays open, but a stranger cannot spend the account's daily model budget."""
        from office import server as srv_mod
        saved = config.GOALS_PER_HOUR_ANON, config.GOALS_ANON_DAILY
        config.GOALS_PER_HOUR_ANON, config.GOALS_ANON_DAILY = 1, 5
        self.addCleanup(setattr, config, "GOALS_PER_HOUR_ANON", saved[0])
        self.addCleanup(setattr, config, "GOALS_ANON_DAILY", saved[1])
        srv_mod.reset_goal_rate()
        self.assertEqual(self.call("POST", "/api/goals", {"text": "a visitor's first try"})[0].status, 202)
        second = self.call("POST", "/api/goals", {"text": "a visitor's second try"})
        self.assertEqual(second[0].status, 429)
        self.assertIn("too many requests", second[1]["error"])
        r, _ = self.call("POST", "/api/signup", {"email": "limit@example.com", "password": "a long password"})
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        csrf = self.call("GET", "/api/me", headers=cookie)[1]["csrf"]
        self.assertEqual(self.call("POST", "/api/goals", {"text": "an account's goal"}, dict(cookie, **{"X-CSRF": csrf}))[0].status, 202)

    def test_the_open_demo_has_a_daily_ceiling_across_all_visitors(self):
        from office import server as srv_mod
        saved = config.GOALS_PER_HOUR_ANON, config.GOALS_ANON_DAILY
        config.GOALS_PER_HOUR_ANON, config.GOALS_ANON_DAILY = 100, 2
        self.addCleanup(setattr, config, "GOALS_PER_HOUR_ANON", saved[0])
        self.addCleanup(setattr, config, "GOALS_ANON_DAILY", saved[1])
        srv_mod.reset_goal_rate()
        self.assertEqual(self.call("POST", "/api/goals", {"text": "one"})[0].status, 202)
        self.assertEqual(self.call("POST", "/api/goals", {"text": "two"})[0].status, 202)
        third = self.call("POST", "/api/goals", {"text": "three"})
        self.assertEqual(third[0].status, 429)
        self.assertIn("used its allowance for today", third[1]["error"])

    def test_accounts_off_means_the_demo_is_unchanged(self):
        config.ACCOUNTS = False
        self.assertEqual(self.call("POST", "/api/signup", {"email": "g@example.com", "password": "a long password"})[0].status, 404)
        self.assertEqual(self.call("GET", "/api/state")[0].status, 200)

if __name__ == "__main__": unittest.main()
