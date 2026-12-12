"""A deliverable longer than the output limit is written in segments, not cut off.

The bakery month-pack case: the model hit the 4096-token ceiling mid-document, the task ended "done" with a
truncated file, and the manager honestly reported a blocked deliverable. The fix is to ask for the
continuation, so the ceiling stops being a cliff."""
import unittest

from office import agents, config, db
from office.llm import Block, LLMResponse
from tests.helpers import fresh


def seg(text, stop="max_tokens"):
    return LLMResponse([Block("text", text=text)], stop, 100, 100, [{"type": "text", "text": text}])


class Scripted:
    """Answers with a fixed list of responses, then repeats the last one."""
    def __init__(self, responses): self.responses, self.i = responses, 0
    def complete(self, *a, **k):
        r = self.responses[min(self.i, len(self.responses) - 1)]
        self.i += 1
        return r


class ADeliverableIsWrittenInSegments(unittest.TestCase):
    def setUp(self):
        fresh(); self.emp = db.employee_by_role("Copywriter")

    def test_a_cut_off_deliverable_is_continued(self):
        llm = Scripted([seg("# Week 1\nMonday: plan."), seg("Tuesday: post."), seg("Wednesday: review.", "end_turn")])
        r = agents.run_agent(self.emp, "Write the month pack", llm, announce=False)
        self.assertEqual(r.status, "ok")
        self.assertIn("Week 1", r.text)
        self.assertIn("Tuesday: post.", r.text, "the continuation should be joined to what came before")
        self.assertIn("Wednesday: review.", r.text)
        self.assertNotIn("cut short", r.text)
        self.assertEqual(llm.i, 3)

    def test_a_writer_that_never_finishes_stops_at_the_segment_limit_and_says_so(self):
        saved = config.MAX_SEGMENTS
        config.MAX_SEGMENTS = 3
        self.addCleanup(setattr, config, "MAX_SEGMENTS", saved)
        llm = Scripted([seg("part %d" % i) for i in range(10)])
        r = agents.run_agent(self.emp, "Write the month pack", llm, announce=False)
        self.assertEqual(r.status, "ok")
        self.assertIn("cut short", r.text, "the honest note stays for the case where segments run out")
        self.assertEqual(llm.i, 3, "it must stop at the limit instead of calling the model for ever")


if __name__ == "__main__": unittest.main()
