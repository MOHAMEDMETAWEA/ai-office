"""Delete and reset: a visitor's mess must be removable, and a failure must say what actually failed."""
import http.client, json, threading, time, unittest
from office import config, db, server
from tests.helpers import fresh

ADMIN = "test-admin-token"

class Base(unittest.TestCase):
    def setUp(self):
        # Clean-up is behind a token now: a stranger may use the demo, not wipe it. These tests are the operator.
        fresh(); config.ADMIN_TOKEN = ADMIN
        self.srv = server.make_server("127.0.0.1", 0); self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
    def tearDown(self): self.srv.shutdown(); self.srv.server_close(); config.ADMIN_TOKEN = ""
    def call(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request(method, path, json.dumps(body) if body is not None else None,
                  {"Content-Type": "application/json", "X-Office-Admin": ADMIN})
        r = c.getresponse(); b = r.read(); c.close()
        try: return r.status, json.loads(b)
        except ValueError: return r.status, b
    def wait_goal(self, gid, timeout=25):
        end = time.time() + timeout
        while time.time() < end:
            s, g = self.call("GET", "/api/goals/" + gid)
            if s == 200 and g["status"] in ("done", "needs_attention", "failed"): return g
            time.sleep(0.15)
        self.fail("goal did not finish")

class Delete(Base):
    def test_delete_goal_removes_tasks_runs_and_report(self):
        s, r = self.call("POST", "/api/goals", {"text": "Launch a coffee brand"}); gid = r["goal_id"]
        g = self.wait_goal(gid); self.assertEqual(len(g["tasks"]), 4)
        s, out = self.call("DELETE", "/api/goals/" + gid); self.assertEqual(s, 200); self.assertEqual(out["deleted"], gid)
        self.assertEqual(self.call("GET", "/api/goals/" + gid)[0], 404)
        st = self.call("GET", "/api/state")[1]
        self.assertEqual(st["goals"], []); self.assertEqual(st["tasks"], [])
        self.assertEqual(db.q("SELECT * FROM runs"), [])                 # usage rows went too
        self.assertGreater(len(db.q("SELECT * FROM audit_log")), 0)     # the trail survives: it records what happened
        self.assertEqual(self.call("DELETE", "/api/goals/" + gid)[0], 404)

    def test_delete_task_leaves_the_goal(self):
        s, r = self.call("POST", "/api/goals", {"text": "Launch a tea brand"}); gid = r["goal_id"]
        g = self.wait_goal(gid); tid = g["tasks"][0]["id"]
        self.assertEqual(self.call("DELETE", "/api/tasks/" + tid)[0], 200)
        self.assertEqual(self.call("GET", "/api/tasks/" + tid)[0], 404)
        self.assertEqual(self.call("GET", "/api/goals/" + gid)[0], 200)
        self.assertEqual(len(self.call("GET", "/api/goals/" + gid)[1]["tasks"]), 3)

    def test_reset_clears_work_but_keeps_the_team_and_skills(self):
        self.call("POST", "/api/goals", {"text": "Launch a coffee brand"})
        self.call("POST", "/api/catalog/hire", {"key": "sales-rep"})
        s, _ = self.call("POST", "/api/reset"); self.assertEqual(s, 200)
        st = self.call("GET", "/api/state")[1]
        self.assertEqual((st["goals"], st["tasks"], st["approvals"]), ([], [], []))
        self.assertEqual(len(st["employees"]), 9)
        self.assertEqual(len(self.call("GET", "/api/skills")[1]), 43)

    def test_delete_needs_a_known_id(self):
        self.assertEqual(self.call("DELETE", "/api/goals/nope")[0], 404)
        self.assertEqual(self.call("DELETE", "/api/tasks/nope")[0], 404)
        self.assertEqual(self.call("DELETE", "/api/employees/emp_1")[0], 404)

class RacesWithARunningGoal(Base):
    """Reset or delete while a goal is mid-run must leave nothing behind, not even an orphan row."""

    def _wait_until(self, predicate, timeout=20.0, step=0.02):
        """A barrier, not a sleep. The old version slept 0.25s and hoped the reset landed mid-run; whether it did
        depended on the machine, so the test passed or failed on a millisecond window and taught nothing either way."""
        end = time.time() + timeout
        while time.time() < end:
            if predicate(): return True
            time.sleep(step)
        return False

    def _counts(self):
        return (len(db.q("SELECT * FROM runs")), len(db.q("SELECT * FROM tasks")), len(db.q("SELECT * FROM evals")))

    def test_reset_during_a_running_goal_leaves_no_orphans(self):
        config.MOCK_DELAY = 0.05                       # slow enough that the run is still going when we reset
        try:
            s, r = self.call("POST", "/api/goals", {"text": "Launch a coffee brand"}); self.assertEqual(s, 202)
            # Wait for the worker to have actually written something, so the reset lands while it is writing.
            self.assertTrue(self._wait_until(lambda: self._counts() != (0, 0, 0)),
                            "the worker never wrote a row, so the test never reached the state it is about")
            self.assertEqual(self.call("POST", "/api/reset")[0], 200)
            # Then wait for the worker to stop writing, rather than for a fixed number of seconds: a row written
            # after the reset is exactly what this test is for, and a fixed sleep can finish before it arrives.
            settled = self._wait_until(lambda: self._counts() == (0, 0, 0) and self._stable(), timeout=20.0, step=0.05)
            self.assertTrue(settled, "the worker never settled, so the assertion below cannot say anything")
            st = self.call("GET", "/api/state")[1]
            self.assertEqual(st["goals"], [], "a goal survived the reset")
            self.assertEqual(st["tasks"], [], "a task survived the reset")
            self.assertEqual(self._counts(), (0, 0, 0),
                             f"rows were written after the reset: runs/tasks/evals = {self._counts()}; "
                             f"runs={db.q('SELECT id, goal_id, status FROM runs')}")
            self.assertTrue(settled)
        finally:
            config.MOCK_DELAY = 0

    def _stable(self):
        """True when the row counts have not changed for half a second, i.e. the in-flight worker has stopped."""
        last = self._counts(); end = time.time() + 1.0
        while time.time() < end:
            time.sleep(0.05); now = self._counts()
            if now != last: return False
        return True

    def test_delete_during_a_running_goal_leaves_no_orphans(self):
        config.MOCK_DELAY = 0.05
        try:
            s, r = self.call("POST", "/api/goals", {"text": "Launch a tea brand"}); gid = r["goal_id"]
            time.sleep(0.25)
            self.assertEqual(self.call("DELETE", "/api/goals/" + gid)[0], 200)
            time.sleep(2.0)
            st = self.call("GET", "/api/state")[1]
            self.assertEqual(st["goals"], [])
            self.assertEqual(st["tasks"], [])
            self.assertEqual(db.q("SELECT * FROM tasks"), [])
        finally:
            config.MOCK_DELAY = 0

class ApprovalHistory(Base):
    """An approval that has been decided must stay visible: the whole promise is that nothing happens without it."""

    def test_approved_and_rejected_stay_listed(self):
        s, a = self.call("POST", "/api/catalog/hire", {"key": "sales-rep"}); self.assertEqual(s, 202)
        self.assertEqual(self.call("POST", f"/api/approvals/{a['id']}/approve")[0], 200)
        s, b = self.call("POST", "/api/catalog/hire", {"key": "accountant"}); self.assertEqual(s, 202)
        self.assertEqual(self.call("POST", f"/api/approvals/{b['id']}/reject", {"reason": "not now"})[0], 200)
        st = self.call("GET", "/api/state")[1]
        self.assertEqual(st["approvals"], [])                       # nothing pending
        decided = {d["id"]: d for d in st["decided"]}
        self.assertEqual(len(decided), 2)
        self.assertEqual(decided[a["id"]]["status"], "approved")
        self.assertIn("Employee Hany created", decided[a["id"]]["result"])
        self.assertEqual(decided[b["id"]]["status"], "rejected")
        self.assertEqual(decided[b["id"]]["result"], "not now")
        self.assertTrue(all(d["resolved_at"] for d in st["decided"]))

    def test_a_failed_approval_is_recorded_as_failed(self):
        from office import approvals
        a = db.create_approval("create_employee", "Hire a duplicate", {"name": "Layla", "role": "HR Manager",
              "job_description": "x" * 40, "tools": [], "skills": []}, db.employee_by_role("General Manager")["id"])
        with self.assertRaises(ValueError): approvals.approve(a["id"])      # name already exists
        st = self.call("GET", "/api/state")[1]
        failed = [d for d in st["decided"] if d["id"] == a["id"]]
        self.assertEqual(len(failed), 1); self.assertEqual(failed[0]["status"], "failed")

class Versions(Base):
    """A revision must keep the text it replaced: 'what did it say before we fixed it' is the buyer's question."""

    def test_a_revision_keeps_the_previous_deliverable(self):
        from office import orchestrator
        from office.llm import get_llm
        gid = db.create_goal("Launch a coffee brand"); e = db.employee_by_role("Copywriter")
        t = db.create_task(gid, "Draft headline options", "x", e["id"], db.employee_by_role("General Manager")["id"])
        orchestrator.work_task(t, get_llm())
        first = db.get_task(t["id"])["output"]
        self.assertTrue(first)
        orchestrator.work_task(db.get_task(t["id"]), get_llm(), feedback="make it shorter")
        vs = db.list_versions(t["id"])
        self.assertEqual(len(vs), 1); self.assertEqual(vs[0]["output"], first)
        self.assertNotEqual(db.get_task(t["id"])["output"], first)
        s, d = self.call("GET", f"/api/tasks/{t['id']}"); self.assertEqual(s, 200)
        self.assertEqual(len(d["versions"]), 1); self.assertIn("headline", d["versions"][0]["output"].lower())

    def test_versions_die_with_the_goal(self):
        from office import orchestrator
        from office.llm import get_llm
        gid = db.create_goal("g2"); e = db.employee_by_role("Copywriter")
        t = db.create_task(gid, "Draft headline options", "x", e["id"], db.employee_by_role("General Manager")["id"])
        orchestrator.work_task(t, get_llm()); orchestrator.work_task(db.get_task(t["id"]), get_llm(), feedback="shorter")
        self.call("DELETE", "/api/goals/" + gid)
        self.assertEqual(db.q("SELECT * FROM task_versions"), [])

class CostPerTask(Base):
    def test_the_task_detail_states_what_it_cost_in_money(self):
        s, r = self.call("POST", "/api/goals", {"text": "Launch a coffee brand"}); gid = r["goal_id"]
        g = self.wait_goal(gid)
        for t in g["tasks"]:
            s, d = self.call("GET", "/api/tasks/" + t["id"])
            self.assertIn("cost_usd", d)
            self.assertGreaterEqual(d["cost_usd"], 0)
            self.assertEqual(d["cost_usd"], round(d["usage"]["i"]/1e6*config.price_in() + d["usage"]["o"]/1e6*config.price_out(), 4))

class AuditTrail(Base):
    def test_the_trail_survives_deleting_the_work_it_describes(self):
        s, r = self.call("POST", "/api/goals", {"text": "Launch a coffee brand"}); gid = r["goal_id"]
        self.wait_goal(gid)
        before = len(db.q("SELECT * FROM audit_log"))
        self.assertGreater(before, 0)
        self.call("DELETE", "/api/goals/" + gid)
        self.assertEqual(len(db.q("SELECT * FROM audit_log")), before)
        self.assertEqual(self.call("POST", "/api/reset")[0], 200)
        self.assertEqual(len(db.q("SELECT * FROM audit_log")), before)

    def test_the_export_names_who_did_what_and_when(self):
        s, r = self.call("POST", "/api/goals", {"text": "Launch a tea brand"})
        self.wait_goal(r["goal_id"])
        s, body = self.call("GET", "/api/audit.csv")
        self.assertEqual(s, 200)
        text = body.decode() if isinstance(body, bytes) else body
        lines = text.strip().splitlines()
        self.assertEqual(lines[0].split(",")[:4], ["time", "employee", "role", "tool"])
        self.assertGreater(len(lines), 2)
        # Planning is one JSON reply now, so the row that names the planner is "plan" rather than a create_task
        # tool call. What this test is for is unchanged: the export names who did what, and the General Manager
        # who decided the work must not be the one person missing from the record.
        self.assertIn("plan", text)
        self.assertIn("General Manager", text)
        self.assertIn("task(s) planned", text)
        s, js = self.call("GET", "/api/audit?limit=5")
        self.assertEqual(s, 200); self.assertLessEqual(len(js["rows"]), 5)
        self.assertTrue(all("tool" in r and "ts" in r for r in js["rows"]))

class AProviderThatDiesMidRun(Base):
    def test_a_report_that_fails_still_closes_the_goal(self):
        """A provider dying after the work is done used to leave the goal "in_progress" for ever: the review
        call raised, nothing caught it, and the page showed a goal that would never finish."""
        from unittest import mock
        from office import orchestrator
        class Dies:
            def complete(self, *a, **k): raise RuntimeError("Connection reset by peer")
        real = orchestrator.run_agent
        head = orchestrator.REVIEW.split("{")[0][:24]
        def guarded(emp, prompt, llm, goal_id=None):
            if prompt.startswith(head): raise RuntimeError("Connection reset by peer")
            return real(emp, prompt, llm, goal_id)
        gid = db.create_goal("Prepare my morning brief")
        gm = db.employee_by_role("General Manager")
        db.create_task(gid, "Write the brief", "Write the morning brief for tomorrow.", gm["id"], gm["id"])
        with mock.patch.object(orchestrator, "run_agent", guarded):
            g = orchestrator.execute_goal(gid, Dies())
        self.assertNotEqual(g["status"], "in_progress", "the goal was left running with nothing running")
        self.assertEqual(g["status"], "needs_attention")
        self.assertIn("could not write the report", g["report"])
        self.assertIn("Connection reset by peer", g["report"])

class RealErrors(Base):
    def test_a_failed_model_call_is_reported_as_itself(self):
        """No API key must read as a key problem, not as 'the manager created no tasks'."""
        from office import orchestrator
        class Dead:
            def complete(self, *a, **k): raise RuntimeError("OPENROUTER_API_KEY is not set")
        gid = db.create_goal("Prepare my morning brief")
        g = orchestrator.run_goal("Prepare my morning brief", Dead(), gid)
        self.assertEqual(g["status"], "failed")
        self.assertNotIn("created no tasks", g["report"])
        # The report is the customer's: it says the office is busy, and never names a key, a provider or a quota.
        # The sentence no longer promises a resume that never comes: a model that did not answer says so, and the
        # goal is still there to start again. What the test guards is that no provider wording reaches the person.
        self.assertIn("did not answer", g["report"].lower())
        for word in ("OPENROUTER", "API_KEY", "quota", "UTC"):
            self.assertNotIn(word, g["report"])

    def test_a_failed_task_keeps_the_reason_in_its_output(self):
        from office import orchestrator
        class Dead:
            def complete(self, *a, **k): raise RuntimeError("quota exceeded")
        gid = db.create_goal("g"); e = db.employee_by_role("Copywriter")
        t = db.create_task(gid, "Write a headline", "one line", e["id"], db.employee_by_role("General Manager")["id"])
        orchestrator.work_task(t, Dead())
        self.assertEqual(db.get_task(t["id"])["status"], "blocked")
        # The task keeps the reason an operator needs; the goal report is where the customer reads a sentence.
        self.assertIn("quota exceeded", db.get_task(t["id"])["output"])

if __name__ == "__main__": unittest.main()


def tearDownModule():
    # Runs after this module's last test: if the module left config changed, the failure names this file rather
    # than showing up as a 401 in whichever module ran next.
    from tests import helpers
    helpers.assert_globals_clean(__name__)
