"""A reviewer must be able to read the Word file the task before it produced.

The failure this locks down, in the reviewer's own words: "I'm unable to read the contents of ... because the file
is in binary .docx format and I don't have a way to extract the text from it here." Every goal that produced a
document and then reviewed it ended unproven because of it.
"""
import unittest
from tests.helpers import fresh
from office import artefacts, db, tools


class AReviewerCanReadAWordFile(unittest.TestCase):
    def setUp(self):
        fresh()
        self.gm = db.employee_by_role("General Manager")

    def test_the_text_comes_back_in_reading_order(self):
        body = artefacts.docx_bytes("عنوان عربي\n\nFirst English line.\nSecond English line.")
        text, why = artefacts.text_of("tips.docx", body)
        self.assertIsNone(why)
        self.assertIn("عنوان عربي", text)
        self.assertIn("First English line.", text)
        self.assertLess(text.index("عنوان عربي"), text.index("First English line."))
        self.assertLess(text.index("First English line."), text.index("Second English line."))

    def test_read_file_hands_the_reviewer_the_words_not_the_zip(self):
        gid = db.create_goal("اكتب نصائح في ملف Word")
        writer = db.create_task(gid, "Write the tips", "write", self.gm["id"], self.gm["id"])
        artefacts.write(writer["id"], "tips.docx", "نصيحة واحدة: اعمل عرض افتتاح.\nOne tip: run an opening offer.")
        db.update_task(writer["id"], "done", "wrote it")
        reviewer = db.create_task(gid, "Review the tips", "review", self.gm["id"], self.gm["id"])
        class Ctx:
            task_id = reviewer["id"]
            employee = self.gm
        out = tools.read_file(Ctx(), {"name": "tips.docx"})
        self.assertIn("اعمل عرض افتتاح", out)
        self.assertIn("run an opening offer", out)
        self.assertNotIn("PK", out)

    def test_an_unreadable_format_says_so_plainly(self):
        text, why = artefacts.text_of("photo.png", b"\x89PNG\r\n\x1a\n0000")
        self.assertIsNone(text)
        self.assertIn("cannot read", why)


class AProviderRefusalIsAWait(unittest.TestCase):
    def test_a_chain_refusal_parks_but_a_broken_task_does_not(self):
        """The discriminator is a refusal, not any model error: a worker that breaks must stay visible as blocked,
        while a provider that says no is a wait that ends by itself."""
        from office import orchestrator
        self.assertTrue(orchestrator._chain_refused("LLMError: the model is busy right now: every provider in the chain refused"))
        self.assertFalse(orchestrator._chain_refused("LLMError: worker down"))
        self.assertFalse(orchestrator._chain_refused("the task produced no file"))


if __name__ == "__main__":
    unittest.main()
