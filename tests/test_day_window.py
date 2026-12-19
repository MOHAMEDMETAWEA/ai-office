"""A refusal names a window, and the window decides the response.

Both arrive as 429. "Please try again in 21.5s" is a queue: the provider is busy for a minute, and closing it until
midnight throws away every call it had left - on 19 Dec a tokens-per-minute 429 closed groq with 963 of its 1000
calls unspent and left the office with one leg. "tokens per day (TPD)" is a quota: waiting inside the same day cannot
fix it, so the provider is closed and the chain climbs. The status code cannot tell them apart; the provider's own
words can.
"""
import unittest

from office import llm
from tests.helpers import fresh

TPM = ('HTTP 429 rate limited by groq: {"error":{"message":"Rate limit reached for model `llama-3.3-70b-versatile` '
       'in organization `org_x` on tokens per minute (TPM): Limit 12000, Used 11900, Requested 3434, please try '
       'again in 21.5s"}}')
TPD = ('HTTP 429 rate limited by groq: {"error":{"message":"Rate limit reached for model `llama-3.3-70b-versatile` '
       'on tokens per day (TPD): Limit 100000, Used 99000, Requested 3434, please try again in 20m0s"}}')
OPENROUTER_DAY = "HTTP 429 rate limited (OpenRouter free tier: 50 requests/day, 20/minute): free-models-per-day"


class TheWindowInTheWords(unittest.TestCase):
    def test_a_per_minute_refusal_is_not_a_day(self):
        self.assertFalse(llm.day_window(TPM))

    def test_a_per_day_refusal_is_a_day(self):
        self.assertTrue(llm.day_window(TPD))

    def test_openrouters_own_daily_counter_reads_as_a_day(self):
        self.assertTrue(llm.day_window(OPENROUTER_DAY))

    def test_a_bare_retry_hint_is_not_a_day(self):
        self.assertFalse(llm.day_window("rate limited: please try again in 4s"))


class TheProviderStaysOpenAfterAPerMinuteRefusal(unittest.TestCase):
    def setUp(self):
        fresh()
        llm._HEALTH.clear()
        llm._EXHAUSTED.clear()

    def _run(self, message):
        class Busy:
            label = "groq"

            def complete(self, *a, **k):
                raise llm.LLMError(message, fallback=True)

        class Good:
            label = "gemini"

            def complete(self, *a, **k):
                return "answered by the second leg"

        answer = llm.RouterLLM([("groq", Busy()), ("gemini", Good())]).complete(
            "s", [{"role": "user", "content": "x"}], [])
        return answer

    def test_a_per_minute_429_leaves_the_provider_open_for_the_rest_of_the_day(self):
        self.assertEqual(self._run(TPM), "answered by the second leg")
        self.assertIsNone(llm.exhausted("groq"), "a per-minute refusal closed the provider for the whole day")

    def test_a_per_day_429_closes_it(self):
        self.assertEqual(self._run(TPD), "answered by the second leg")
        self.assertIsNotNone(llm.exhausted("groq"), "a daily quota did not close the provider")


class TheSecondLegCanAnswerAToolCall(unittest.TestCase):
    """Gemini is not scoped out of tool calls any more: the signature it demands is echoed back (test_thought_signature)."""

    def test_gemini_is_not_marked_as_unable_to_answer_tools(self):
        self.assertNotEqual(llm.PROVIDERS.get("gemini", {}).get("tools", True), False)


if __name__ == "__main__":
    unittest.main()
