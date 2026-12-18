import io, json, time, unittest, zipfile
from office import artefacts, config, db, evals, orchestrator, skills
from office.llm import ScriptedLLM, text_resp, tool_resp
from tests.test_server import Api
from tests.helpers import fresh

class V15Api(Api):
    def test_search_zip_and_create_skill(self):
        st, r = self.call("POST", "/api/goals", {"text": "Launch a campaign for a bakery"}); gid = r["goal_id"]
        self.wait(lambda: db.get_goal(gid)["status"] == "done", 60)
        st, s = self.call("GET", "/api/search?q=headline"); self.assertEqual(st, 200); self.assertTrue(s["tasks"]); self.assertIn("headline", s["tasks"][0]["snippet"].lower())
        self.assertEqual(self.call("GET", "/api/search?q=x")[0], 400)
        self.assertEqual(self.call("GET", "/api/search?q=%25_%25")[1]["tasks"], [])          # wildcards are escaped
        st, z = self.call("GET", f"/api/goals/{gid}/export.zip"); self.assertEqual(st, 200)
        names = zipfile.ZipFile(io.BytesIO(z)).namelist(); self.assertEqual(names[0], "00-report.md"); self.assertGreaterEqual(len(names), 5)
        self.assertEqual(self.call("GET", "/api/goals/nope/export.zip")[0], 404)
        body = {"name": "my-checklist", "description": "A custom checklist.", "body": "# Checklist\n1. Do the thing carefully.\n2. Check it."}
        self.assertEqual(self.call("POST", "/api/skills", body)[0], 201)
        self.assertEqual(self.call("POST", "/api/skills", body)[0], 409)
        self.assertEqual(self.call("POST", "/api/skills", {**body, "name": "Bad Name"})[0], 400)
        self.assertEqual(self.call("POST", "/api/skills", {**body, "name": "../x"})[0], 400)
        self.assertEqual(self.call("GET", "/api/skills/my-checklist")[1]["body"].splitlines()[0], "# Checklist")

    def test_all_mock_deliverables_pass_every_check(self):
        st, r = self.call("POST", "/api/goals", {"text": "Launch a campaign for a tea brand"}); gid = r["goal_id"]
        self.wait(lambda: db.get_goal(gid)["status"] == "done", 60)
        for t in db.list_tasks(gid):
            ev = db.q1("SELECT score, details FROM evals WHERE task_id=? ORDER BY id DESC LIMIT 1", (t["id"],))
            self.assertEqual(ev["score"], 1.0, (t["title"], ev["details"]))

class AutoRevise(unittest.TestCase):
    def test_thin_output_triggers_exactly_one_revision(self):
        fresh(); config.AUTO_REVISE = 0.9
        try:
            copy = db.employee_by_role("Copywriter"); gid = db.create_goal("Tea launch")
            t = db.create_task(gid, "Headlines", "Write headlines", copy["id"], None)
            n = {"i": 0}
            def h(system, messages):
                n["i"] += 1
                return text_resp("ok" if n["i"] == 1 else "# Headlines\n1. Warm cups, warm days.\n2. Tea, unhurried.\n3. Steep a little joy.\n\nI recommend option 1 because it leads with the benefit.")
            llm = ScriptedLLM(h)
            # This test is about the revision loop, so the proof a real employee would write is put on the task
            # first; the evidence gate has its own tests and must not decide this one.
            # The proof a real employee would write: over the gate's 40 non-space characters, so the task can be
            # done and the revision loop is what this test measures.
            artefacts.write(t["id"], "headlines.md",
                            "# Headlines\n1. Warm cups, warm days.\n2. Tea, unhurried.\n3. Steep a little joy.")
            orchestrator.work_task(t, llm)
            self.assertEqual(n["i"], 2)
            self.assertIn("Automatic quality check", str(llm.calls[1][1][0]["content"]))
            self.assertEqual(db.get_task(t["id"])["status"], "done"); self.assertIn("recommend", db.get_task(t["id"])["output"])
            self.assertEqual(db.q1("SELECT score FROM evals WHERE task_id=? ORDER BY id DESC LIMIT 1", (t["id"],))["score"], 1.0)
            # a second thin output after feedback does not loop
            n["i"] = -10; config.AUTO_REVISE = 0.9
            t2 = db.create_task(gid, "Again", "x", copy["id"], None)
            artefacts.write(t2["id"], "again.md", "again, but long enough that the file itself is not the reason it stops")
            llm2 = ScriptedLLM(lambda s, m: text_resp("no")); orchestrator.work_task(t2, llm2); self.assertEqual(len(llm2.calls), 2)
        finally: config.AUTO_REVISE = 0

    def test_off_by_default(self):
        fresh(); self.assertEqual(config.AUTO_REVISE, 0)
        copy = db.employee_by_role("Copywriter"); gid = db.create_goal("x"); t = db.create_task(gid, "H", "w", copy["id"], None)
        llm = ScriptedLLM(lambda s, m: text_resp("ok")); orchestrator.work_task(t, llm); self.assertEqual(len(llm.calls), 1)

    def test_placeholder_detected(self):
        fresh(); e = db.employee_by_role("Executive Assistant")
        sc, ch = evals.check_task({"id": "x", "status": "done", "output": "# Brief\n\nTODO fill in the schedule for the day properly please."}, e)
        self.assertFalse(ch["no_placeholder_text"]); self.assertLess(sc, 1)
if __name__ == "__main__": unittest.main()
