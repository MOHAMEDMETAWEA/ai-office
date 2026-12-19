"""The standard for a delivered Word file, kept as a fixture rather than as a story.

This file came out of the live office on 19 Dec 2026 (goal_cc57f4b1, task_76f3fde3): a real .docx produced from the
model's markdown, downloaded with no cookies, 1,379 bytes, PK header. It carries Arabic headings and bullets and no
markdown marks. If a future change puts "**" back into a document, this fails here instead of in a customer's Word.
"""
import os, unittest
from office import artefacts

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "review-draft-2026-12-19.docx")


class TheLiveWordFile(unittest.TestCase):
    def test_it_is_a_real_word_file(self):
        body = open(FIXTURE, "rb").read()
        self.assertTrue(body.startswith(b"PK"))
        self.assertEqual(len(body), 1379)

    def test_its_text_reads_back_with_no_markdown_marks(self):
        body = open(FIXTURE, "rb").read()
        text, why = artefacts.text_of("review-draft-2026-12-19.docx", body)
        self.assertIsNone(why)
        self.assertIn("نصائح عملية لتسويق مقهى صغير", text)
        self.assertIn("التاريخ: 2026-12-19", text)
        self.assertNotIn("**", text)
        self.assertNotIn("<w:", text)
        self.assertGreaterEqual(len(text.splitlines()), 4)

    def test_a_future_write_of_the_same_markdown_keeps_it_clean(self):
        """The fixture is the input as well as the proof: writing its own text back must stay free of marks."""
        text, _ = artefacts.text_of("x.docx", open(FIXTURE, "rb").read())
        again, why = artefacts.text_of("y.docx", artefacts.docx_bytes(text))
        self.assertIsNone(why)
        self.assertNotIn("**", again)
        self.assertIn("نصائح عملية لتسويق مقهى صغير", again)
