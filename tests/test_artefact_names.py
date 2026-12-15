"""Two tasks in one goal must not end up with the same file name.

A goal that ended "done" with two proof chips pointing at one name is what this test is for: the evidence gate
counted the file twice because it asked whether a file exists, not whether the owner can tell two of them apart.
"""
import unittest

from tests import helpers
from office import artefacts, db, evals


class UniqueNames(unittest.TestCase):
    def setUp(self):
        helpers.fresh()
        self.gid = db.create_goal("morning brief", "in_progress")      # returns the goal id
        emp = db.list_employees()[0]
        self.a = db.create_task(self.gid, "first brief", "write it", emp["id"], emp["id"])
        self.b = db.create_task(self.gid, "second brief", "write it", emp["id"], emp["id"])

    def test_the_second_task_gets_its_own_name(self):
        artefacts.write(self.a["id"], "morning-brief.md", "# one\n\nfirst deliverable")
        artefacts.write(self.b["id"], "morning-brief.md", "# two\n\nsecond deliverable")
        first = db.get_task(self.a["id"])["artefact"]
        second = db.get_task(self.b["id"])["artefact"]
        self.assertEqual(first, "morning-brief.md")
        self.assertNotEqual(first, second)
        self.assertTrue(second.startswith("morning-brief-"))
        self.assertTrue(second.endswith(".md"))
        self.assertTrue(artefacts.exists(self.b["id"], second))
        # both files still exist under their own task: nothing was overwritten
        self.assertTrue(artefacts.exists(self.a["id"], first))

    def test_a_different_name_is_left_alone(self):
        artefacts.write(self.a["id"], "meetings.md", "# one\n\nfirst deliverable")
        artefacts.write(self.b["id"], "inbox.md", "# two\n\nsecond deliverable")
        self.assertEqual(db.get_task(self.a["id"])["artefact"], "meetings.md")
        self.assertEqual(db.get_task(self.b["id"])["artefact"], "inbox.md")

    def test_the_gate_flags_a_name_two_tasks_share(self):
        artefacts.write(self.a["id"], "same.md", "# one\n\nfirst deliverable")
        # a repeated name arriving by any route (an older run, a hand-set artefact) is still not evidence
        db.set_artefact(self.b["id"], "file", "same.md", "same.md")
        db.update_task(self.b["id"], "done", "# two\n\nsecond deliverable")
        task = db.get_task(self.b["id"])
        score, checks = evals.check_task(task, db.get_employee(task["owner_id"]))
        self.assertIn("unique_artefact", checks)
        self.assertFalse(checks["unique_artefact"])
        self.assertLess(score, 1.0)

    def test_the_gate_passes_a_name_of_its_own(self):
        artefacts.write(self.a["id"], "one.md", "# one\n\nfirst deliverable")
        artefacts.write(self.b["id"], "two.md", "# two\n\nsecond deliverable")
        db.update_task(self.b["id"], "done", "# two\n\nsecond deliverable")
        task = db.get_task(self.b["id"])
        score, checks = evals.check_task(task, db.get_employee(task["owner_id"]))
        self.assertTrue(checks["unique_artefact"])


if __name__ == "__main__":
    unittest.main()
