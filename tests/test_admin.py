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
        self.assertEqual(db.q("SELECT * FROM audit_log"), [])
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

class RealErrors(Base):
    def test_a_failed_model_call_is_reported_as_itself(self):
        """No API key must read as a key problem, not as 'the manager created no tasks'."""
        from office import orchestrator
        class Dead:
            def complete(self, *a, **k): raise RuntimeError("OPENROUTER_API_KEY is not set")
        gid = db.create_goal("Prepare my morning brief")
        g = orchestrator.run_goal("Prepare my morning brief", Dead(), gid)
        self.assertEqual(g["status"], "failed")
        self.assertIn("OPENROUTER_API_KEY", g["report"])
        self.assertNotIn("created no tasks", g["report"])

    def test_a_failed_task_keeps_the_reason_in_its_output(self):
        from office import orchestrator
        class Dead:
            def complete(self, *a, **k): raise RuntimeError("quota exceeded")
        gid = db.create_goal("g"); e = db.employee_by_role("Copywriter")
        t = db.create_task(gid, "Write a headline", "one line", e["id"], db.employee_by_role("General Manager")["id"])
        orchestrator.work_task(t, Dead())
        self.assertEqual(db.get_task(t["id"])["status"], "blocked")
        self.assertIn("quota exceeded", db.get_task(t["id"])["output"])

if __name__ == "__main__": unittest.main()
