"""Every call is counted by what it produced, so "sixty-eight calls per task" can be read as work versus refusal."""
import unittest
from office import llm


class Stub:
    def __init__(self, label, outcome):
        self.label, self.outcome, self.calls = label, outcome, 0

    def complete(self, *a, **k):
        self.calls += 1
        if self.outcome == "ok":
            return type("R", (), {"blocks": [], "text": "fine", "input_tokens": 1, "output_tokens": 1})()
        raise llm.LLMError("HTTP 429 rate limited", fallback=True)


class Outcomes(unittest.TestCase):
    def setUp(self):
        llm._CALLS_BY_OUTCOME.clear(); llm._HEALTH.clear()

    def test_a_busy_provider_is_counted_as_rate_limited_and_the_answer_as_productive(self):
        busy, good = Stub("busy", "429"), Stub("good", "ok")
        llm.RouterLLM([("busy", busy), ("good", good)]).complete("s", [{"role": "user", "content": "x"}], [])
        counts = llm.calls_by_outcome()
        self.assertEqual(counts.get("rate_limited"), 1)
        self.assertEqual(counts.get("productive"), 1)

    def test_a_rate_limited_provider_is_not_asked_again_in_the_same_call(self):
        busy, good = Stub("busy", "429"), Stub("good", "ok")
        llm.RouterLLM([("busy", busy), ("good", good)]).complete("s", [{"role": "user", "content": "x"}], [])
        self.assertEqual(busy.calls, 1, "a 429 was retried on the same provider inside one call")
        self.assertEqual(llm.calls_by_outcome().get("rate_limited"), 1)

    def test_a_provider_taken_out_is_counted_as_skipped(self):
        bad, good = Stub("bad", "429"), Stub("good", "ok")
        r = llm.RouterLLM([("bad", bad), ("good", good)])
        for _ in range(llm.FAILS_BEFORE_OUT):
            r.complete("s", [{"role": "user", "content": "x"}], [])
        before = bad.calls
        r.complete("s", [{"role": "user", "content": "x"}], [])
        self.assertEqual(bad.calls, before, "a provider that is out was called anyway")
        self.assertGreaterEqual(llm.calls_by_outcome().get("skipped_out", 0), 1)


if __name__ == "__main__":
    unittest.main()
