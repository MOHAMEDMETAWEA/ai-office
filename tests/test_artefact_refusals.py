"""Refusals in the file writer: the cases that decide whether a bad artefact counts as proof.

These are rows B7 and B7-adjacent of the case matrix. Each asserts both halves: the writer refuses, and nothing is
recorded on the task, so the evidence gate cannot later count a file that was never written.
"""
import unittest

from tests import helpers
from office import artefacts, db


class Refusals(unittest.TestCase):
    def setUp(self):
        helpers.fresh()
        self.gid = db.create_goal("write a file", "in_progress")
        emp = db.list_employees()[0]
        self.t = db.create_task(self.gid, "write it", "write it", emp["id"], emp["id"])

    def _artefact(self):
        return db.get_task(self.t["id"]).get("artefact")

    def test_an_empty_file_is_refused_and_records_nothing(self):
        out = artefacts.write(self.t["id"], "empty.md", "   \n\n  ")
        self.assertTrue(out.startswith("Error:"), out)
        self.assertIsNone(self._artefact())

    def test_an_oversized_file_is_refused_and_records_nothing(self):
        big = "x" * (artefacts.MAX_BYTES + 1)
        out = artefacts.write(self.t["id"], "huge.md", big)
        self.assertTrue(out.startswith("Error:"), out[:80])
        self.assertIn("larger than one artefact", out)
        self.assertIsNone(self._artefact())

    def test_a_name_cannot_climb_out_of_its_task_folder(self):
        out = artefacts.write(self.t["id"], "../../etc/passwd", "# deliverable\n\ncontent")
        self.assertFalse(out.startswith("Error:"), out[:80])
        name = self._artefact()
        self.assertNotIn("..", name)
        self.assertNotIn("/", name)
        self.assertTrue(artefacts.exists(self.t["id"], name))

    def test_a_good_file_is_recorded(self):
        out = artefacts.write(self.t["id"], "brief.md", "# brief\n\nwhat was delivered")
        self.assertFalse(out.startswith("Error:"), out[:80])
        self.assertEqual(self._artefact(), "brief.md")


if __name__ == "__main__":
    unittest.main()
