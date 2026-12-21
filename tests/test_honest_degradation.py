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
        self._real_chain = llm._chain          # restored by identity in tearDown, not by reloading the module
        llm._EXHAUSTED.clear()
        llm._HEALTH.clear()
        llm._SPENT.clear()

    def _chain(self, labels):
        llm._chain = lambda: [(l, object()) for l in labels]     # the router's list, without building clients

    def tearDown(self):
        # Put the real _chain back by identity. Reloading office.llm here built a second LLMError class, while every
        # module that had imported the first one still caught that: the full suite then failed in modules that pass
        # on their own (test_openrouter, test_server), and the reload was the only thing that made it order-dependent.
        llm._chain = self._real_chain

    def test_no_open_leg_when_every_provider_is_closed_for_its_day(self):
        self._chain(["openrouter", "groq", "gemini"])
        for p in ("openrouter", "groq", "gemini"):
            llm.exhaust(p, "provider daily limit", "tokens per day (TPD)")
        self.assertEqual(llm.open_legs(tools=True), [])

    def test_a_leg_that_is_not_closed_is_still_capacity(self):
        self._chain(["openrouter", "gemini"])
        llm.exhaust("openrouter", "provider daily limit", "tokens per day (TPD)")
        self.assertEqual(llm.open_legs(tools=True), ["gemini"])

    def test_a_named_per_day_quota_closes_the_leg_and_a_per_minute_one_does_not(self):
        """The named limit decides, not the sentence: Google writes the same words for a minute and for a day."""
        per_day = ('HTTP 429: {"error": {"code": 429, "message": "You exceeded your current quota, please check your '
                   'plan and billing details.", "status": "RESOURCE_EXHAUSTED", "details": [{"@type": "type.googleapis.com/'
                   'google.rpc.QuotaFailure", "violations": [{"quotaId": '
                   '"GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaMetric": '
                   '"generativelanguage.googleapis.com/generate_content_free_tier_requests"}]}]}}')
        per_minute = per_day.replace("GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                     "GenerateRequestsPerMinutePerProjectPerModel-FreeTier")
        self.assertTrue(llm.day_window(per_day))
        self.assertFalse(llm.day_window(per_minute))
        # No named limit at all: the sentence proves nothing, so it is a short backoff, never a day.
        self.assertFalse(llm.day_window('HTTP 429: {"error": {"code": 429, "message": "You exceeded your current '
                                        'quota, please check your plan and billing details."}}'))
        self.assertFalse(llm.day_window("please try again in 21.5s"))
        # A provider that names the day in words still closes it.
        self.assertTrue(llm.day_window("tokens per day (TPD) limit reached"))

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
