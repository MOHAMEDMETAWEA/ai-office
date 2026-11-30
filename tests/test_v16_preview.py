import unittest
from office import db, skills, tools
from tests.helpers import fresh
NEW = ["calendar-scheduling", "deliverable-qa", "untrusted-content-handling"]
class Preview3(unittest.TestCase):
    def test_installed_valid_and_assigned(self):
        fresh(); have = skills.list_skills()
        for n in NEW:
            self.assertIn(n, have); b = skills.load(n); self.assertTrue(600 < len(b) < 4000); self.assertNotIn("version:", b[:200])
            self.assertTrue(any(n in (e.get("skills") or []) for e in db.list_employees()), n)
    def test_tools_named_in_calendar_skill_exist_and_are_granted(self):
        fresh(); b = skills.load("calendar-scheduling"); a = db.employee_by_role("Executive Assistant")
        for t in ("calendar_list", "calendar_create_event", "email_search"): self.assertIn(t, b); self.assertIn(t, a["tools"])
    def test_every_employee_with_skill_can_load_it(self):
        fresh()
        for e in db.list_employees():
            for n in e["skills"]: self.assertIn("load_skill", e["tools"], (e["name"], n)); self.assertIn(n, skills.list_skills())
if __name__ == "__main__": unittest.main()
