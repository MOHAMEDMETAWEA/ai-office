import json, unittest
from office import db, seed, skills, agents
from tests.helpers import fresh
class V16(unittest.TestCase):
    def test_versioned_upgrade_keeps_custom_and_newer(self):
        fresh(); d = skills._dir()
        (d / "ad-review" / "SKILL.md").write_text("---\nname: ad-review\ndescription: old\n---\nold body that is long enough to count here.\n")
        (d / "storyboard" / "SKILL.md").write_text("---\nname: storyboard\ndescription: edited\nversion: 3\n---\nUser edited newer body, long enough.\n")
        skills.write_skill("my-own-skill", "Mine.", "# Mine\nCustom body for the CEO that is long enough.")
        seed.seed()
        self.assertEqual(skills.version("ad-review"), 2); self.assertIn("P1", skills.load("ad-review"))
        self.assertIn("User edited", skills.load("storyboard")); self.assertIn("Custom body", skills.load("my-own-skill"))
    def test_migration_adds_missing_skills_once_and_keeps_jd(self):
        fresh(); e = db.employee_by_role("Copywriter")
        db.x("UPDATE employees SET skills=? WHERE id=?", (json.dumps(["copywriting-style", "my-private"]), e["id"])); db.x("DELETE FROM meta")
        jd = e["job_description"]; seed.seed(); e = db.get_employee(e["id"])
        self.assertIn("deliverable-qa", e["skills"]); self.assertIn("my-private", e["skills"]); self.assertEqual(e["job_description"], jd)
        db.x("UPDATE employees SET skills=? WHERE id=?", (json.dumps(["copywriting-style"]), e["id"])); seed.seed()
        self.assertNotIn("deliverable-qa", db.get_employee(e["id"])["skills"])          # migration is one-shot
    def test_goal_decomposition_matches_wave_model(self):
        fresh(); b = skills.load("goal-decomposition"); self.assertIn("waves", b); self.assertNotIn("never sees another task", b.lower())
    def test_prompt_tells_employees_to_load_skills(self):
        # The instruction changed on purpose: a skill loaded once stays in the conversation, and reloading it was
        # three to seven wasted round trips per task. The prompt must still tell the employee to load it - once.
        fresh(); sys_p = agents.build_system(db.employee_by_role("Copywriter"))
        self.assertIn("Load each skill you need with load_skill(name) ONCE", sys_p)
        self.assertIn("Never load the same skill twice in one task", sys_p)
    def test_bundled_skill_tools_exist(self):
        from office import tools
        known = set(tools.REGISTRY) if hasattr(tools, "REGISTRY") else None
        if known is None: self.skipTest("no registry")
        import re
        for n in skills.list_skills():
            for t in re.findall(r"`((?:email|calendar|create|list|request|propose|load|web)_[a-z_]+)`", skills.load(n)): self.assertIn(t, known, (n, t))
if __name__ == "__main__": unittest.main()
