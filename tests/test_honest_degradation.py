"""A closed office says so at the door, not after it has taken the work.

On 19 Dec every leg was out (openrouter 50/50 by our counter, groq at its tokens-per-day, gemini at a free quota that
429ed on its 14th call while our counter read 13 of 200). A goal submitted then was planned and its tasks parked
until 00:15 - a queue holding a person's work for eleven hours, which looks like the product and is not. The office
now answers at submit: one sentence, in the person's language, and no goal row.
"""
import unittest

from office import config, llm, server
from tests.helpers import fresh


class AClosedOffice(unittest.TestCase):
    def setUp(self):
        fresh()
        llm._EXHAUSTED.clear()
        llm._HEALTH.clear()
        llm._SPENT.clear()

    def _chain(self, labels):
        llm._chain = lambda: [(l, object()) for l in labels]     # the router's list, without building clients

    def tearDown(self):
        import importlib
        importlib.reload(llm)                                    # put the real _chain back for later modules

    def test_no_open_leg_when_every_provider_is_closed_for_its_day(self):
        self._chain(["openrouter", "groq", "gemini"])
        for p in ("openrouter", "groq", "gemini"):
            llm.exhaust(p, "provider daily limit", "tokens per day (TPD)")
        self.assertEqual(llm.open_legs(tools=True), [])

    def test_a_leg_that_is_not_closed_is_still_capacity(self):
        self._chain(["openrouter", "gemini"])
        llm.exhaust("openrouter", "provider daily limit", "tokens per day (TPD)")
        self.assertEqual(llm.open_legs(tools=True), ["gemini"])

    def test_google_quota_wording_closes_the_leg_for_the_day(self):
        """It is a quota, not a queue: the office must not keep asking a key that will refuse until it resets."""
        self.assertTrue(llm.day_window('HTTP 429: {"error": {"code": 429, "message": "You exceeded your current '
                                       'quota, please check your plan and billing details."}}'))
        self.assertFalse(llm.day_window("please try again in 21.5s"))

    def test_the_sentence_is_in_the_persons_language_and_says_tomorrow(self):
        ar = server._closed_text("اكتب 3 نصائح لمقهى")
        en = server._closed_text("write three tips for a cafe")
        self.assertIn("منتصف الليل", ar)
        self.assertNotIn("midnight", ar)
        self.assertIn("midnight", en)
        self.assertNotIn("منتصف", en)

    def test_mock_mode_is_not_a_closed_office(self):
        """Tests and a local run have no providers by design; refusing there would break every other path."""
        config.LLM_PROVIDER = "mock"
        self.assertTrue(server._legs_open())


if __name__ == "__main__":
    unittest.main()
