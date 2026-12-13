"""The durability check has to tell the truth in both directions, and has to refuse to guess.

A check that only ever passes is worse than no check, so these tests run it against a service that keeps its data,
one that loses it, one that keeps the company but loses the goal's report, and one that was never restarted. The
service here is a fake HTTP layer: it answers the same paths with the same shapes, and `survives` decides what is
still there when the check comes back after the restart.
"""
import unittest

from office import durability


class FakeService:
    """Enough of the office's HTTP surface for the check, with a switch for what survives a restart."""

    def __init__(self, survives=True, keeps_report=True):
        self.survives, self.keeps_report = survives, keeps_report
        self.users, self.companies, self.goals, self.sessions = {}, {}, {}, {}
        self.restarted = False

    def restart(self):
        """What a restart does to a container with an ephemeral disk: everything not in a database is gone."""
        self.restarted = True

    def __call__(self, base, path, method="GET", body=None, cookie=None, csrf=None, timeout=None):
        body = body or {}
        who = self.sessions.get((cookie or "").split("=")[-1])
        if path == "/api/signup":
            self.users[body["email"]] = body["password"]
            self.companies[body["email"]] = body.get("company", "")
            token = "tok-" + str(len(self.sessions) + 1)
            self.sessions[token] = body["email"]
            return 201, {"user": {"email": body["email"]}}, [f"office_session={token}; Path=/; HttpOnly"]
        if path == "/api/signin":
            if self.users.get(body["email"]) != body["password"]:
                return 401, {"error": "email or password is wrong"}, []
            if self.restarted and not self.survives:
                return 401, {"error": "email or password is wrong"}, []
            token = "tok-" + str(len(self.sessions) + 1)
            self.sessions[token] = body["email"]
            return 200, {"user": {"email": body["email"]}}, [f"office_session={token}; Path=/; HttpOnly"]
        if path == "/api/me":
            if not who: return 401, {"error": "not signed in"}, []
            return 200, {"user": {"email": who}, "csrf": "csrf-token"}, []
        if path == "/api/company" and method == "POST":
            if not who: return 401, {"error": "not signed in"}, []
            if csrf != "csrf-token": return 403, {"error": "bad csrf"}, []
            self.companies[who] = body["name"]
            return 200, {"name": body["name"]}, []
        if path == "/api/company":
            if not who: return 401, {"error": "not signed in"}, []
            kept = self.companies.get(who, "") if (self.survives or not self.restarted) else ""
            return 200, {"name": kept}, []
        if path == "/api/goals" and method == "POST":
            if not who: return 401, {"error": "not signed in"}, []
            if csrf != "csrf-token": return 403, {"error": "bad csrf"}, []
            gid = "goal_" + str(len(self.goals) + 1)
            self.goals[gid] = {"id": gid, "text": body["text"], "status": "done", "report": "the manager's report"}
            return 202, {"goal_id": gid}, []
        if path.startswith("/api/goals/"):
            if not who: return 401, {"error": "not signed in"}, []
            g = self.goals.get(path.rsplit("/", 1)[-1])
            if not g: return 404, {"error": "goal not found"}, []
            if self.restarted and self.survives and not self.keeps_report:
                return 200, {**g, "report": ""}, []
            return 200, g, []
        return 404, {"error": "no such path"}, []


class TheCheckTellsTheTruth(unittest.TestCase):
    def run_check(self, service, **kw):
        return durability.check("http://office.test", run_restart=service.restart, call=service, sleep=lambda s: None, **kw)

    def test_data_that_survives_a_restart_is_reported_as_survived(self):
        result = self.run_check(FakeService())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["stage"], "read_after_restart")
        self.assertEqual(result["found_company"], result["expected_company"])
        self.assertTrue(result["report_identical"])

    def test_data_that_is_lost_is_reported_as_lost(self):
        result = self.run_check(FakeService(survives=False))
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "signin_after_restart")

    def test_a_company_that_survives_without_its_report_is_not_a_pass(self):
        result = self.run_check(FakeService(keeps_report=False))
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["stage"], "read_after_restart")
        self.assertFalse(result["report_identical"])

    def test_a_write_that_fails_is_not_reported_as_a_pass(self):
        service = FakeService()

        def call(base, path, method="GET", body=None, cookie=None, csrf=None, timeout=None):
            if path == "/api/company" and method == "POST":
                return 400, {"error": "company name must be 2 to 60 characters"}, []
            return service(base, path, method, body, cookie, csrf)

        result = durability.check("http://office.test", run_restart=service.restart, call=call, sleep=lambda s: None)
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "write_company")

    def test_no_restart_can_never_be_a_durability_verdict(self):
        """A write and a read in the same process says nothing about durability, so the check refuses to answer."""
        service = FakeService()
        result = durability.check("http://office.test", call=service, sleep=lambda s: None)
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "no_restart")
        self.assertEqual(result["verdict"], "not proven")

    def test_the_command_line_refuses_to_run_without_a_restart_command(self):
        with self.assertRaises(SystemExit):
            durability.main(["--base-url", "http://office.test"])

    def test_a_goal_that_never_finishes_is_not_a_pass(self):
        service = FakeService()
        service.goals["goal_1"] = {"id": "goal_1", "text": "x", "status": "planning", "report": None}

        def call(base, path, method="GET", body=None, cookie=None, csrf=None, timeout=None):
            if path == "/api/goals" and method == "POST":
                return 202, {"goal_id": "goal_1"}, []
            return service(base, path, method, body, cookie, csrf)

        result = durability.check("http://office.test", run_restart=service.restart, call=call,
                                  sleep=lambda s: None, goal_timeout=0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "goal_never_finished")


if __name__ == "__main__":
    unittest.main()
