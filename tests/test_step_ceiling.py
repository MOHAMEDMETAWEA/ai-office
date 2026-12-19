"""A task that runs out of steps says so, keeps what it produced, and names what is missing.

Eight steps cut a legitimate task in half on a free model, and the customer was told the task "did not finish" with
no number and no statement of what was left. The cap is 14 now, it is named in the sentence, and the partial work is
kept with a plain line about what is unfinished.
"""
import unittest
from office import config, db, orchestrator
from tests.helpers import fresh


class ASpentTaskIsHonest(unittest.TestCase):
    def setUp(self):
        fresh()
        self.gm = db.employee_by_role("General Manager")

    def test_the_cap_is_fourteen_and_the_sentence_names_it(self):
        self.assertEqual(config.MAX_STEPS, 14)

    def test_the_arabic_message_names_the_cap_and_what_is_unfinished(self):
        gid = db.create_goal("اكتب 3 نصائح في ملف Word")
        t = db.create_task(gid, "إنشاء مستند Word بالعربية", "write the file", self.gm["id"], self.gm["id"])

        class Res:
            status, error, text = "max_steps", "", "الشغل اللي خلص"
        out = orchestrator.blocked_text(Res(), t, "الشغل اللي خلص")
        self.assertIn("14", out)
        self.assertIn("إنشاء مستند Word بالعربية", out)      # what is missing is named
        self.assertIn("الشغل اللي خلص", out)                  # the partial work is kept, not thrown away

    def test_the_english_message_does_the_same(self):
        gid = db.create_goal("write three tips in a Word file")
        t = db.create_task(gid, "Create the Word document", "write it", self.gm["id"], self.gm["id"])

        class Res:
            status, error, text = "max_steps", "", "the work so far"
        out = orchestrator.blocked_text(Res(), t, "the work so far")
        self.assertIn("14", out)
        self.assertIn("Create the Word document", out)
        self.assertIn("the work so far", out)


class ADocNameNeverHoldsDocxBytes(unittest.TestCase):
    def setUp(self):
        fresh()
        self.gm = db.employee_by_role("General Manager")

    def test_a_dot_doc_name_is_renamed_to_docx(self):
        from office import artefacts
        gid = db.create_goal("اكتب نصائح")
        t = db.create_task(gid, "Draft", "write", self.gm["id"], self.gm["id"])
        artefacts.write(t["id"], "tips.doc", "نصيحة واحدة")
        task = db.get_task(t["id"])
        self.assertTrue(task["artefact"].endswith(".docx"), task["artefact"])
        body, _ = artefacts.read(t["id"], task["artefact"])
        self.assertTrue(body.startswith(b"PK"))
