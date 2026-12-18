"""The hosted plan's pace: one goal a day on a free office, and an operator can switch the office on by hand.

The pace is enforced where goals are created, so the refusal arrives in the POST the person is waiting on rather
than as a red row a minute later, and the count it refuses on is the same one /api/state shows in the header.
"""
import http.client, json, threading, unittest
from office import config, server
from tests.helpers import fresh

class PlanPace(unittest.TestCase):
    def setUp(self):
        fresh(); config.ACCOUNTS = True; config.ACCOUNTS_DB = config.DB_PATH.replace(".db", "-accounts.db")
        config.ADMIN_TOKEN = "operator-token"
        server.reset_rate(); server._AUTH_TRIES.clear()
        if server._accounts is not None: server._accounts = None
        self.srv = server.make_server("127.0.0.1", 0); self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        config.ACCOUNTS, config.ADMIN_TOKEN = False, ""
        server._AUTH_TRIES.clear()

    def call(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request(method, path, json.dumps(body) if body is not None else None,
                  {"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse(); b = r.read(); c.close()
        try: return r, json.loads(b) if b else {}
        except ValueError: return r, b

    def office(self, email):
        """A signed-in office: the cookies and the CSRF header a browser would send."""
        r, _ = self.call("POST", "/api/signup", {"email": email, "password": "a long password",
                                                 "name": "Plan", "company": "Plan Co"})
        self.assertEqual(r.status, 201)
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        _, me = self.call("GET", "/api/me", headers=cookie)
        self.assertTrue(me.get("workspace"))
        return {**cookie, "X-CSRF": me["csrf"]}

    def test_a_free_office_has_no_daily_wall(self):
        """The owner's rule: a customer never meets a usage cap, daily or monthly. The count is reported, not enforced.

        This used to assert a one-goal-a-day wall with a queued second goal. The wall was removed on purpose - a
        refused or queued goal until a calendar resets is the same wall in slower motion - so the test now asserts
        what replaced it: the second goal starts, and the state carries no daily allowance to run out of."""
        h = self.office("free@example.com")
        r, _ = self.call("POST", "/api/goals", {"text": "Write a welcome email for a new customer"}, h)
        self.assertIn(r.status, (200, 202))
        r, b = self.call("POST", "/api/goals", {"text": "Write a second welcome email"}, h)
        self.assertIn(r.status, (200, 202))
        self.assertTrue(b.get("goal_id"))          # it started; it was not refused and not parked on a counter
        for word in ("midnight", "UTC", "quota", "provider", "limit reached"):
            self.assertNotIn(word, str(b).lower())
        _, st = self.call("GET", "/api/state", headers=h)
        self.assertEqual(st["plan"].get("goals_per_day", 0), 0)      # no daily wall is advertised
        self.assertNotIn("goals_left", st["plan"])

    def test_an_operator_switches_the_office_on_and_the_next_goal_runs(self):
        h = self.office("paid@example.com")
        self.assertIn(self.call("POST", "/api/goals", {"text": "the first goal"}, h)[0].status, (200, 202))
        self.assertEqual(self.call("POST", "/api/goals", {"text": "the blocked one"}, h)[0].status, 202)
        self.assertEqual(self.call("POST", "/api/admin/plan",
                                   {"email": "paid@example.com", "plan": "paid"})[0].status, 403)
        r, b = self.call("POST", "/api/admin/plan", {"email": "paid@example.com", "plan": "paid"},
                         {"X-Office-Admin": "operator-token"})
        self.assertEqual(r.status, 200); self.assertEqual(b["plan"], "paid"); self.assertEqual(len(b["workspaces"]), 1)
        self.assertIn(self.call("POST", "/api/goals", {"text": "the second goal"}, h)[0].status, (200, 202))
        _, st = self.call("GET", "/api/state", headers=h)
        self.assertEqual(st["plan"]["plan"], "paid"); self.assertEqual(st["plan"]["goals_per_day"], 0)

    def test_an_unknown_plan_is_refused_and_the_office_stays_free(self):
        h = self.office("typo@example.com")
        r, b = self.call("POST", "/api/admin/plan", {"email": "typo@example.com", "plan": "vip"},
                         {"X-Office-Admin": "operator-token"})
        self.assertEqual(r.status, 400); self.assertIn("unknown plan", b["error"])
        _, st = self.call("GET", "/api/state", headers=h)
        self.assertEqual(st["plan"]["plan"], "free")

    def test_a_private_install_with_accounts_off_is_not_capped(self):
        config.ACCOUNTS = False
        self.assertIn(self.call("POST", "/api/goals", {"text": "one"})[0].status, (200, 202))
        self.assertIn(self.call("POST", "/api/goals", {"text": "two"})[0].status, (200, 202))
        _, st = self.call("GET", "/api/state")
        self.assertEqual(st["plan"], {"plan": "unmetered", "goals_today": 0, "goals_per_day": 0})

if __name__ == "__main__":
    unittest.main()
