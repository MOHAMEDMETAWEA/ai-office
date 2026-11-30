import time, unittest
from office import db, skills
from tests.test_server import Api

class V14(Api):
    def test_skills_catalog_and_assignment(self):
        st, cat = self.call("GET", "/api/skills")
        self.assertEqual(st, 200); names = {c["name"] for c in cat}
        self.assertGreaterEqual(len(names), 31)
        for n in ("competitor-analysis", "prd-writing", "meeting-minutes", "goal-decomposition", "skill-authoring"): self.assertIn(n, names)
        # every skill an employee holds exists, and every skill has a real body
        for e in db.list_employees():
            for s in e["skills"]: self.assertIn(s, names)
        for c in cat: self.assertGreater(len(skills.load(c["name"])), 200, c["name"])
        st, one = self.call("GET", "/api/skills/prd-writing"); self.assertEqual(st, 200); self.assertIn("Acceptance criteria", one["body"]); self.assertIn("Youssef", one["used_by"])
        self.assertEqual(self.call("GET", "/api/skills/..%2Fetc")[0], 404); self.assertEqual(self.call("GET", "/api/skills/nope")[0], 404)

    def test_state_has_mode(self):
        st, s = self.call("GET", "/api/state"); self.assertTrue(s["mode"]["mock"])

    def test_revise_and_retry(self):
        st, r = self.call("POST", "/api/goals", {"text": "Launch a campaign for a tea brand"}); gid = r["goal_id"]
        self.wait(lambda: db.get_goal(gid)["status"] in ("done", "needs_attention"), 60)
        t = next(x for x in db.list_tasks(gid) if x["status"] == "done" and "Copywriter" in (db.get_employee(x["owner_id"]) or {}).get("role", ""))
        self.assertEqual(self.call("POST", f"/api/tasks/{t['id']}/revise", {})[0], 400)      # feedback required
        self.assertEqual(self.call("POST", "/api/tasks/nope/revise", {"feedback": "x"})[0], 404)
        st, _ = self.call("POST", f"/api/tasks/{t['id']}/revise", {"feedback": "Make it warmer and shorter"}); self.assertEqual(st, 202)
        self.assertTrue(self.wait(lambda: "Applied CEO feedback" in (db.get_task(t["id"])["output"] or ""), 30))
        self.assertEqual(db.get_task(t["id"])["status"], "done")
        db.update_task(t["id"], "blocked", "Run failed: x")
        self.assertEqual(self.call("POST", f"/api/tasks/{t['id']}/retry")[0], 202)
        self.assertTrue(self.wait(lambda: db.get_task(t["id"])["status"] == "done", 30))
if __name__ == "__main__": unittest.main()
