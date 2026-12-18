"""Evidence: a task is done only when it wrote something the owner can open.

The claim this product makes is that a finished task carries proof, so the gate is tested where it is enforced -
in work_task - and the file is tested through the route the owner actually clicks, not through the module alone.
"""
import http.client, json, os, threading, unittest

from office import artefacts, config, db, server
from office.agents import RunResult
from tests.helpers import fresh


class Evidence(unittest.TestCase):
    def setUp(self):
        fresh()
        config.ACCOUNTS = False
        server.reset_rate()
        self.srv = server.make_server("127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()

    def call(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request(method, path, json.dumps(body) if body is not None else None,
                  {"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse(); b = r.read(); c.close()
        try:
            return r, json.loads(b) if b else {}
        except ValueError:
            return r, b

    def a_task(self, title="Write the launch plan"):
        emps = db.list_employees()
        gid = db.create_goal("ship something")
        return db.create_task(gid, title, "a concrete deliverable", emps[0]["id"], emps[1]["id"])

    def test_a_written_file_is_recorded_on_the_task_and_served_back_to_the_owner(self):
        t = self.a_task()
        out = artefacts.write(t["id"], "launch-plan.md", "# Launch plan\n\nStep one.")
        self.assertIn("Wrote launch-plan.md", out)
        row = db.get_task(t["id"])
        self.assertEqual(row["artefact_kind"], "file")
        self.assertEqual(row["artefact"], "launch-plan.md")
        r, body = self.call("GET", "/api/artefacts/%s/launch-plan.md" % t["id"])
        self.assertEqual(r.status, 200)
        self.assertIn("Step one", body if isinstance(body, str) else body.decode())

    def test_an_empty_file_is_refused_because_it_proves_nothing(self):
        t = self.a_task()
        out = artefacts.write(t["id"], "empty.md", "   \n\n")
        self.assertTrue(out.startswith("Error:"))
        self.assertIsNone(db.get_task(t["id"])["artefact"])

    def test_a_name_cannot_climb_out_of_its_own_task_folder(self):
        t = self.a_task()
        artefacts.write(t["id"], "../../escape.md", "trying to escape")
        self.assertTrue(os.path.isfile(os.path.join(artefacts.folder(t["id"]), "escape.md")))
        self.assertFalse(os.path.isfile(os.path.join(config.DATA_DIR, "escape.md")))
        r, _ = self.call("GET", "/api/artefacts/%s/..%%2F..%%2Fescape.md" % t["id"])
        self.assertEqual(r.status, 404)

    def test_a_file_belonging_to_another_task_is_not_served(self):
        mine, other = self.a_task("mine"), self.a_task("other")
        artefacts.write(other["id"], "secret.md", "not yours")
        r, _ = self.call("GET", "/api/artefacts/%s/secret.md" % mine["id"])
        self.assertEqual(r.status, 404)

    def test_a_task_that_finishes_without_a_file_is_unproven_and_says_so(self):
        from office import orchestrator
        saved = orchestrator.run_agent
        orchestrator.run_agent = lambda *a, **k: RunResult("here is my report", "ok", 1, 10, 10)
        try:
            t = self.a_task()
            orchestrator.work_task(db.get_task(t["id"]), None)
        finally:
            orchestrator.run_agent = saved
        row = db.get_task(t["id"])
        self.assertEqual(row["status"], "unproven")
        self.assertIn("Not proven", row["output"])
        self.assertIsNone(row["artefact"])

    def test_a_task_with_a_file_is_done(self):
        from office import orchestrator
        saved = orchestrator.run_agent
        def fake(emp, prompt, llm, goal_id=None, task_id=None, **k):
            # The evidence gate now asks for something an owner can actually use: a file that exists, holds bytes
            # and carries more than a stub. Fifteen characters is a claim, not a deliverable.
            body = "# Report\n\nThe work: three findings, the numbers behind them and what to do next.\n"
            artefacts.write(task_id, "report.md", body)
            return RunResult(body, "ok", 1, 10, 10)
        orchestrator.run_agent = fake
        try:
            t = self.a_task()
            orchestrator.work_task(db.get_task(t["id"]), None)
        finally:
            orchestrator.run_agent = saved
        row = db.get_task(t["id"])
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["artefact"], "report.md")

    def test_the_board_reads_the_evidence_from_the_state_endpoint(self):
        t = self.a_task()
        artefacts.write(t["id"], "proof.md", "the work")
        _, st = self.call("GET", "/api/state")
        row = [x for x in st["tasks"] if x["id"] == t["id"]][0]
        self.assertEqual(row["artefact"], "proof.md")
        self.assertEqual(row["artefact_kind"], "file")


if __name__ == "__main__":
    unittest.main()
