"""The HTTP side of identity: cookies, CSRF, throttling, and the duplicate-email answer."""
import http.client, json, threading, time, unittest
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

    def test_a_member_can_close_their_own_account_and_its_workspace(self):
        """The member's own path: no token, the email typed back, and everything of theirs goes with it."""
        r, b = self.call("POST", "/api/signup", {"email": "closing@example.com", "password": "a long password",
                                                 "name": "Closing", "company": "Closing Co"})
        self.assertEqual(r.status, 201)
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        _, me = self.call("GET", "/api/me", headers=cookie)
        csrf, workspace = me["csrf"], me["workspace"]
        self.assertTrue(workspace)
        h = {**cookie, "X-CSRF": csrf}
        r, _ = self.call("DELETE", "/api/account", {"confirm": "wrong@example.com"}, h)
        self.assertEqual(r.status, 400)
        self.assertEqual(self.call("GET", "/api/me", headers=cookie)[0].status, 200)   # still there
        r, b = self.call("DELETE", "/api/account", {"confirm": "closing@example.com"}, h)
        self.assertEqual(r.status, 200)
        self.assertEqual(b["deleted_workspaces"], [workspace])
        self.assertEqual(self.call("GET", "/api/me", headers=cookie)[0].status, 401)
        self.assertEqual(self.call("POST", "/api/signin",
                                   {"email": "closing@example.com", "password": "a long password"})[0].status, 401)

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

    def test_the_open_demo_is_read_only_for_a_visitor(self):
        """Accounts on: a visitor may look at the demo and must not be able to spend a single model call."""
        from office import server as srv_mod
        srv_mod.reset_goal_rate()
        emp = self.call("GET", "/api/state")[1]["employees"][0]["id"]
        for path, body in (("/api/goals", {"text": "a visitor's try"}),
                           ("/api/chat", {"employee_id": emp, "text": "one word"}),
                           ("/api/catalog/hire", {"key": "sales-rep"})):
            r, b = self.call("POST", path, body)
            self.assertEqual(r.status, 401, f"{path} let a visitor through: {r.status} {b}")
            self.assertIn("sign in", b["error"])

    def test_an_account_has_an_hourly_allowance(self):
        from office import server as srv_mod
        saved = config.GOALS_PER_HOUR_USER
        config.GOALS_PER_HOUR_USER = 2
        self.addCleanup(setattr, config, "GOALS_PER_HOUR_USER", saved)
        srv_mod.reset_goal_rate()
        r, _ = self.call("POST", "/api/signup", {"email": "allow@example.com", "password": "a long password"})
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        csrf = self.call("GET", "/api/me", headers=cookie)[1]["csrf"]
        h = dict(cookie, **{"X-CSRF": csrf})
        # The hourly allowance is its own gate. The hosted plan's one-goal-a-day pace is tested in test_plan.py and
        # would answer this test's second goal first, so this office runs on the paid plan for the length of the test.
        from office import tenancy
        tenancy.Memberships().set_plan(self.call("GET", "/api/me", headers=cookie)[1]["workspace"], "paid")
        self.assertEqual(self.call("POST", "/api/goals", {"text": "one"}, h)[0].status, 202)
        self.assertEqual(self.call("POST", "/api/goals", {"text": "two"}, h)[0].status, 202)
        third = self.call("POST", "/api/goals", {"text": "three"}, h)
        self.assertEqual(third[0].status, 429)
        self.assertIn("allowance", third[1]["error"])

    def test_the_model_budget_stops_a_goal_before_the_provider_does(self):
        """The header shows the day's calls against the budget, so the budget has to mean something. It did not: a run
        that crossed it kept calling the provider, the provider answered 429, and the task turned red a minute later,
        which told the person a number they were shown had no effect. At the limit the goal is refused in the response
        they are waiting on, and resetting the office still works because that is not spending."""
        from office import server as srv_mod
        self.addCleanup(setattr, config, "DAILY_REQUEST_LIMIT", config.DAILY_REQUEST_LIMIT)
        self.addCleanup(setattr, srv_mod.evals, "calls_today", srv_mod.evals.calls_today)
        config.DAILY_REQUEST_LIMIT = 50
        srv_mod.evals.calls_today = lambda: 50              # exactly at the number the header draws the line at
        r, _ = self.call("POST", "/api/signup", {"email": "budget@example.com", "password": "a long password"})
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        csrf = self.call("GET", "/api/me", headers=cookie)[1]["csrf"]
        h = dict(cookie, **{"X-CSRF": csrf})
        refused = self.call("POST", "/api/goals", {"text": "write a launch note"}, h)
        self.assertEqual(refused[0].status, 429, refused[1])
        self.assertIn("budget is used up", refused[1]["error"])
        self.assertIn("50", refused[1]["error"])
        self.assertIn("0 of 50 calls left today", refused[1]["error"])
        self.assertGreater(refused[1]["resets_at"], time.time(), "the reset time travels as a timestamp the page formats")
        self.assertEqual(self.call("POST", "/api/reset", {"data": True}, h)[0].status, 200,
                         "resetting the office is not spending the model, so the budget must not block it")

    def test_a_member_can_delete_a_goal_in_their_own_workspace(self):
        """The delete button is shown to every signed-in customer, so the server has to allow it. It used to demand
        the admin token, which meant the button always answered 403: a control that cannot work is worse than none.
        An id that is not in this workspace is not found at all, because the lookup runs inside the request's scope."""
        r, _ = self.call("POST", "/api/signup", {"email": "del@example.com", "password": "a long password"})
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        csrf = self.call("GET", "/api/me", headers=cookie)[1]["csrf"]
        h = dict(cookie, **{"X-CSRF": csrf})
        made = self.call("POST", "/api/goals", {"text": "a goal to delete"}, h)
        self.assertEqual(made[0].status, 202, made[1])
        gid = made[1]["goal_id"]
        gone = self.call("DELETE", f"/api/goals/{gid}", None, h)
        self.assertEqual(gone[0].status, 200, gone[1])
        self.assertEqual(self.call("GET", f"/api/goals/{gid}", headers=cookie)[0].status, 404)
        self.assertEqual(self.call("DELETE", "/api/goals/goal_not_mine_at_all", None, h)[0].status, 404,
                         "an id from another workspace must be not-found here, not deleted")

    def test_the_operator_mints_a_recovery_code_and_the_customer_spends_it(self):
        """There is no email sender yet, so a forgotten password used to be the end of the account. The operator
        mints a one-time code with the admin token, the customer sets their own password with it, and the code
        dies on use: the old password stops working and a second attempt with the same code is refused."""
        r, _ = self.call("POST", "/api/signup", {"email": "rec@example.com", "password": "a long password"})
        self.assertEqual(r.status, 201)
        was = config.ADMIN_TOKEN
        config.ADMIN_TOKEN = "operator-secret"
        try:
            self.assertEqual(self.call("POST", "/api/admin/recovery", {"email": "rec@example.com"})[0].status, 403,
                             "without the operator token there is no way in")
            self.assertEqual(self.call("POST", "/api/admin/recovery", {"email": "rec@example.com"},
                                       {"X-Office-Admin": "wrong"})[0].status, 403)
            self.assertEqual(self.call("POST", "/api/admin/recovery", {"email": "nobody@example.com"},
                                       {"X-Office-Admin": "operator-secret"})[0].status, 404)
            r, b = self.call("POST", "/api/admin/recovery", {"email": "rec@example.com"},
                             {"X-Office-Admin": "operator-secret"})
            self.assertEqual(r.status, 200, b)
            code = b["recovery_code"]
            self.assertTrue(code)
        finally:
            config.ADMIN_TOKEN = was
        r, spent = self.call("POST", "/api/recover", {"email": "rec@example.com", "code": code, "new": "a brand new password"})
        self.assertEqual(r.status, 200, spent)
        self.assertTrue(spent["recovery_code"] and spent["recovery_code"] != code, "a spent code is replaced, not reused")
        self.assertEqual(self.call("POST", "/api/signin", {"email": "rec@example.com", "password": "a long password"})[0].status,
                         401, "the old password must stop working")
        self.assertEqual(self.call("POST", "/api/signin", {"email": "rec@example.com", "password": "a brand new password"})[0].status,
                         200, "the password the customer chose must work")
        again = self.call("POST", "/api/recover", {"email": "rec@example.com", "code": code, "new": "another password here"})
        self.assertEqual(again[0].status, 400, "a used recovery code is dead")

    def test_a_dead_session_cookie_says_the_session_ended(self):
        """A cookie that names no session is not a visitor: it is someone whose sign-in ran out, and telling
        them so is the difference between a product that respects them and one that quietly logs them out."""
        dead = {"Cookie": "office_session=not-a-real-session"}
        r, b = self.call("GET", "/api/audit", headers=dead)
        self.assertEqual(r.status, 401)
        self.assertIn("session has ended", b["error"])
        self.assertIn("Max-Age=0", (r.getheader("Set-Cookie") or ""), "the dead cookie should be cleared")
        r2, b2 = self.call("POST", "/api/goals", {"text": "x"}, dead)
        self.assertEqual(r2.status, 401)
        self.assertIn("session has ended", b2["error"])

    def test_a_refusal_is_counted_and_logged(self):
        from office import server as srv
        before = dict(srv._REFUSALS)
        self.assertEqual(self.call("GET", "/api/audit")[0].status, 401)
        self.assertGreater(srv._REFUSALS.get(401, 0), before.get(401, 0), "a refusal left no trace")

    def test_a_bad_parameter_is_a_bad_request_and_never_a_stack(self):
        """A 500 that hands back the exception type and message tells a stranger how the inside is built."""
        from office import db
        r, _ = self.call("POST", "/api/signup", {"email": "err@example.com", "password": "a long password"})
        session = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        cookie = {"Cookie": f"office_session={session}"}
        r, b = self.call("GET", "/api/audit?limit=abc", None, cookie)
        self.assertEqual(r.status, 200, "a bad limit should fall back to the default, not crash")
        self.assertIn("rows", b)

    def test_a_person_can_change_their_password_and_other_sessions_end(self):
        """An account you cannot secure is an account nobody puts a team into. Changing the password must end
        every other session, and must not end the one making the change."""
        r, _ = self.call("POST", "/api/signup", {"email": "pw@example.com", "password": "the old password"})
        s1 = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        r2, _ = self.call("POST", "/api/signin", {"email": "pw@example.com", "password": "the old password"})
        s2 = (r2.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        csrf = self.call("GET", "/api/me", headers={"Cookie": f"office_session={s1}"})[1]["csrf"]
        # a wrong current password changes nothing
        bad = self.call("POST", "/api/password", {"current": "wrong", "new": "a brand new password"},
                        {"Cookie": f"office_session={s1}", "X-CSRF": csrf})
        self.assertEqual(bad[0].status, 400)
        ok = self.call("POST", "/api/password", {"current": "the old password", "new": "a brand new password"},
                       {"Cookie": f"office_session={s1}", "X-CSRF": csrf})
        self.assertEqual(ok[0].status, 200)
        self.assertEqual(self.call("POST", "/api/signin", {"email": "pw@example.com", "password": "the old password"})[0].status, 401)
        self.assertEqual(self.call("POST", "/api/signin", {"email": "pw@example.com", "password": "a brand new password"})[0].status, 200)
        self.assertEqual(self.call("GET", "/api/me", headers={"Cookie": f"office_session={s2}"})[0].status, 401,
                         "the other session should be signed out by the change")
        self.assertEqual(self.call("GET", "/api/me", headers={"Cookie": f"office_session={s1}"})[0].status, 200,
                         "the session that changed the password stays signed in")

    def _owner(self, email):
        r, _ = self.call("POST", "/api/signup", {"email": email, "password": "a long password"})
        tok = (r.getheader("Set-Cookie") or "").split("office_session=")[1].split(";")[0]
        me = self.call("GET", "/api/me", headers={"Cookie": f"office_session={tok}"})[1]
        return dict({"Cookie": f"office_session={tok}"}, **{"X-CSRF": me["csrf"]}), me

    def _state(self, h):
        return self.call("GET", "/api/state", headers=h)[1]

    def test_the_two_axes_are_independent(self):
        """Clear the work and keep the team, or clear the team and keep the work. Each on its own."""
        h, _ = self._owner("axes@example.com")
        self.call("POST", "/api/goals", {"text": "Launch a coffee brand"}, h)
        people = len(self._state(h)["employees"])
        self.assertGreater(people, 0)
        r, b = self.call("POST", "/api/reset", {"data": True, "employees": False}, h)
        self.assertEqual(r.status, 200); self.assertEqual(self._state(h)["goals"], [])
        self.assertEqual(len(self._state(h)["employees"]), people, "clearing the work must keep the team")
        r, b = self.call("POST", "/api/reset", {"employees": True, "data": False}, h)
        self.assertEqual(r.status, 200); self.assertEqual(len(self._state(h)["employees"]), 0)
        self.assertEqual(self.call("POST", "/api/reset", {}, h)[0].status, 400, "say what to clear")

    def test_a_reset_reaches_only_your_own_company(self):
        ha, _ = self._owner("mine@example.com")
        hb, _ = self._owner("theirs@example.com")
        self.call("POST", "/api/goals", {"text": "Launch a tea brand"}, ha)
        self.call("POST", "/api/goals", {"text": "Launch a juice brand"}, hb)
        self.assertEqual(self.call("POST", "/api/reset", {"data": True}, hb)[0].status, 200)
        self.assertEqual(self._state(hb)["goals"], [])
        self.assertTrue(self._state(ha)["goals"], "another company's reset must not touch mine")

    def test_deleting_the_workspace_needs_the_id_typed_back(self):
        h, me = self._owner("bye@example.com")
        self.assertEqual(self.call("DELETE", "/api/company", {"confirm": "nope"}, h)[0].status, 400)
        r, b = self.call("DELETE", "/api/company", {"confirm": me["workspace"]}, h)
        self.assertEqual(r.status, 200); self.assertEqual(b["deleted"], me["workspace"])
        self.assertNotIn(me["workspace"], [w["tenant_id"] for w in self.call("GET", "/api/me", headers=h)[1].get("workspaces", [])])

    def test_accounts_off_means_the_demo_is_unchanged(self):
        config.ACCOUNTS = False
        self.assertEqual(self.call("POST", "/api/signup", {"email": "g@example.com", "password": "a long password"})[0].status, 404)
        self.assertEqual(self.call("GET", "/api/state")[0].status, 200)

if __name__ == "__main__": unittest.main()
