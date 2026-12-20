"""A 429 that names a retry window is a wait, not a day.

Google answers a per-MINUTE burst with "You exceeded your current quota, please check your plan and billing details" -
the same sentence it uses for a daily quota. On 19 Dec that wording closed two healthy Gemini legs, and a five-a-minute
limit looked like a wall at thirteen calls. The rules now: only a window the provider names as a day closes a leg for
the day; a 429 that carries a retry window is a wait, and the wait is the provider's own number; and a leg that refuses
five times in a row with no answer between them is closed, because that is a pattern, not a moment.
"""
import unittest

from office import llm
from tests.helpers import fresh

GOOGLE_QUOTA = ('HTTP 429 rate limited by gemini-lite: [{"error": {"code": 429, "message": "You exceeded your current '
                'quota, please check your plan and billing details.", "status": "RESOURCE_EXHAUSTED", '
                '"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "31s"}]}}]')
GROQ_TPD = ('HTTP 429 rate limited by groq: {"error":{"message":"Rate limit reached for model `x` on tokens per day '
            '(TPD): Limit 100000, Used 99000, Requested 3434, please try again in 20m0s"}}')


class TheWindow(unittest.TestCase):
    def setUp(self):
        fresh()
        llm._HEALTH.clear()
        llm._EXHAUSTED.clear()

    def test_googles_quota_wording_does_not_close_a_leg_for_the_day(self):
        self.assertFalse(llm.day_window(GOOGLE_QUOTA))

    def test_a_tokens_per_day_refusal_does(self):
        self.assertTrue(llm.day_window(GROQ_TPD))

    def test_the_retry_window_is_read_from_the_body(self):
        self.assertEqual(llm.retry_hint(GOOGLE_QUOTA), 31.0)
        self.assertEqual(llm.retry_hint("please try again in 21.5s"), 21.5)
        self.assertIsNone(llm.retry_hint(GROQ_TPD.split("please")[0]))

    def test_a_429_with_a_retry_window_leaves_the_leg_open(self):
        class Busy:
            label = "gemini-lite"

            def complete(self, *a, **k):
                raise llm.LLMError(GOOGLE_QUOTA, fallback=True)

        class Good:
            label = "openrouter"

            def complete(self, *a, **k):
                return "answered by the next leg"

        answer = llm.RouterLLM([("gemini-lite", Busy()), ("openrouter", Good())]).complete(
            "s", [{"role": "user", "content": "x"}], [])
        self.assertEqual(answer, "answered by the next leg")
        self.assertIsNone(llm.exhausted("gemini-lite"),
                          "a rate limit with a retry window closed the provider for the day")

    def test_a_leg_that_keeps_refusing_is_paused_not_closed(self):
        """The chain's own health window is the brake: out for ten minutes, not for the day.

        Closing it for the day is what turned a five-a-minute limit into an evening with no office. A pause costs one
        round of attempts; a day costs the day."""
        class Busy:
            label = "gemini-lite"

            def complete(self, *a, **k):
                raise llm.LLMError(GOOGLE_QUOTA, fallback=True)

        for _ in range(4):
            with self.assertRaises(llm.LLMError):
                llm.RouterLLM([("gemini-lite", Busy())]).complete("s", [{"role": "user", "content": "x"}], [])
        self.assertIsNone(llm.exhausted("gemini-lite"), "a rate limit closed the leg for the day")
        self.assertTrue(llm.provider_health().get("gemini-lite", {}).get("out"),
                        "the leg was neither paused nor closed, so the next call asks it again immediately")


if __name__ == "__main__":
    unittest.main()


class AClosureWrittenByTheOldRule(unittest.TestCase):
    """The record outlives the code that wrote it, so the read has to re-judge it.

    Two Gemini legs were closed for the day at 19:30 by the old rule, on a per-minute 429. After the fix those rows
    were still there and the office still refused every goal. A closure whose own detail names no day is not a day.
    """

    def setUp(self):
        fresh()
        llm._EXHAUSTED.clear()
        llm._SPENT.clear()

    def test_a_google_quota_closure_from_the_old_rule_no_longer_closes_the_leg(self):
        llm.exhaust("gemini-lite", "provider daily limit", GOOGLE_QUOTA)
        self.assertIsNone(llm.exhausted("gemini-lite"))

    def test_a_real_daily_closure_still_holds(self):
        llm.exhaust("groq", "provider daily limit", GROQ_TPD)
        self.assertIsNotNone(llm.exhausted("groq"))


class AnUpstream400(unittest.TestCase):
    """A 400 that is the provider's upstream failing is not this office's bad request.

    OpenRouter passes an upstream failure through as its own 400: "Provider returned error ... DEGRADED function
    cannot be invoked" from the Nvidia backend stopped a whole goal on 20 Dec while three other legs were open.
    """

    def test_an_upstream_failure_climbs_to_the_next_leg(self):
        import json as _json
        from tests.helpers import FakeOpenRouter, or_msg
        from office import llm as L
        body = {"error": {"message": "Provider returned error", "code": 400,
                          "metadata": {"raw": _json.dumps({"status": 400, "detail": "DEGRADED function cannot be "
                                                                                    "invoked"})}}}
        fake = FakeOpenRouter([(400, body), or_msg("answered by the next leg")])
        try:
            client = L.OpenAICompatLLM(fake.url, "k", None, "")
            # Two candidates, because a fallback only matters when there is somewhere to climb to.
            r = client.complete("s", [{"role": "user", "content": "x"}], [], "nvidia/a:free,nvidia/b:free")
            self.assertEqual(r.blocks[0].text, "answered by the next leg")
        finally:
            fake.close()
