"""What today spent is remembered across a restart.

The counter lived in module memory, so every deploy reset it to zero while the provider's daily allowance stayed
spent: the office then spent the next hour rediscovering the refusal one call at a time. The counts are kept in the
install's own database now, and a fresh process reads them back.
"""
import unittest
from tests.helpers import fresh
from office import llm


class SpendSurvives(unittest.TestCase):
    def setUp(self):
        fresh()
        llm._SPENT.clear(); llm._EXHAUSTED.clear(); llm._SPEND_LOADED = False

    def test_a_charge_is_still_there_after_the_process_forgets_everything(self):
        llm.charge("groq", 3)
        self.assertEqual(llm.spent("groq"), 3)
        # what a deploy does: the memory is gone, the database is not
        llm._SPENT.clear(); llm._EXHAUSTED.clear(); llm._SPEND_LOADED = False
        self.assertEqual(llm.spent("groq"), 3, "the count was lost with the process")

    def test_a_provider_closed_for_the_day_stays_closed(self):
        llm.exhaust("gemini", "provider daily limit", "429 per day")
        llm._SPENT.clear(); llm._EXHAUSTED.clear(); llm._SPEND_LOADED = False
        closed = llm.exhausted("gemini")
        self.assertIsNotNone(closed, "a provider that was out came back after a restart")
        self.assertIn("daily", str(closed.get("reason")))


if __name__ == "__main__":
    unittest.main()
