"""Where the calls went, so a reduction has a target instead of a guess.

"13.9 calls per completed task" says the office spends a lot and nothing about which part spends it. A plan read from
the store and a review that costs a call are different problems; the split is counted per request (not per provider
attempt) and reported in today's row.
"""
import unittest

from office import evals, llm
from tests.helpers import fresh


class TheSplit(unittest.TestCase):
    def setUp(self):
        fresh()
        with llm._PHASE_LOCK:
            llm._PHASE_CALLS.clear()

    def test_each_request_is_counted_under_the_phase_that_asked_for_it(self):
        llm.set_phase("plan"); llm._note_phase_call()
        llm.set_phase("task"); llm._note_phase_call(); llm._note_phase_call()
        llm.set_phase("review"); llm._note_phase_call()
        counts = llm.phase_calls()
        self.assertEqual(counts.get("plan"), 1)
        self.assertEqual(counts.get("task"), 2)
        self.assertEqual(counts.get("review"), 1)

    def test_the_split_is_reported_in_the_daily_row(self):
        llm.set_phase("task"); llm._note_phase_call()
        self.assertEqual(evals.metrics()["today"]["calls_by_phase"].get("task"), 1)


if __name__ == "__main__":
    unittest.main()
