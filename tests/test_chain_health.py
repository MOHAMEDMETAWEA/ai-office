"""The chain moves on from a busy provider instantly, and stops calling one that keeps failing.

Two things were wrong and both cost real time today. A 429 made the router sleep twenty seconds and ask the same
provider again before trying anyone else, so one busy provider held up a chain with three idle ones behind it. And a
provider that answered 400 on every single call (gemini, a tool-call shape we build wrong for it) stayed in the chain
as if it were capacity, adding a failed round trip to every request.
"""
import time, unittest
from office import llm


class Stub:
    def __init__(self, label, outcome):
        self.label = label
        self.outcome = outcome          # "ok" | "429" | "400"
        self.calls = 0

    def complete(self, *a, **k):
        self.calls += 1
        if self.outcome == "ok":
            return type("R", (), {"blocks": [], "text": "fine", "input_tokens": 1, "output_tokens": 1})()
        code = 429 if self.outcome == "429" else 400
        raise llm.LLMError(f"HTTP {code} rate limited: nope", fallback=True)


class ChainHealth(unittest.TestCase):
    def setUp(self):
        llm._HEALTH.clear()

    def test_a_429_moves_to_the_next_provider_without_waiting(self):
        a, b = Stub("a", "429"), Stub("b", "ok")
        router = llm.RouterLLM([("a", a), ("b", b)])
        t0 = time.time()
        r = router.complete("s", [{"role": "user", "content": "x"}], [])
        took = time.time() - t0
        self.assertEqual(r.text, "fine")
        self.assertEqual((a.calls, b.calls), (1, 1))
        self.assertLess(took, 3, f"the chain waited {took:.1f}s in front of an idle provider")

    def test_a_provider_that_fails_every_call_is_taken_out_of_the_chain(self):
        bad, good = Stub("bad", "400"), Stub("good", "ok")
        router = llm.RouterLLM([("bad", bad), ("good", good)])
        for _ in range(llm.FAILS_BEFORE_OUT):
            router.complete("s", [{"role": "user", "content": "x"}], [])
        self.assertEqual(bad.calls, llm.FAILS_BEFORE_OUT)
        router.complete("s", [{"role": "user", "content": "x"}], [])
        self.assertEqual(bad.calls, llm.FAILS_BEFORE_OUT)       # not called again while it is out
        self.assertTrue(llm.provider_health()["bad"]["out"])

    def test_one_success_puts_a_provider_back(self):
        flaky, good = Stub("flaky", "400"), Stub("good", "ok")
        router = llm.RouterLLM([("flaky", flaky), ("good", good)])
        router.complete("s", [{"role": "user", "content": "x"}], [])
        flaky.outcome = "ok"
        router.complete("s", [{"role": "user", "content": "x"}], [])
        self.assertEqual(llm.provider_health()["flaky"]["fails"], 0)


if __name__ == "__main__":
    unittest.main()
