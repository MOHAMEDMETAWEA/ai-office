"""A provider that cannot answer a tool call is not capacity for a tool-calling request.

Gemini answered every tool-calling request with HTTP 400 "Function call is missing a thought_signature in
functionCall parts". Asking it first spent a round trip on every request to collect a refusal the next provider would
have answered. It stays in the chain for calls with no tools, where it works - the same reasoning that keeps the
GitHub provider out of the automatic chain.
"""
import unittest
from office import llm
from tests.helpers import fresh


class Recording:
    """A stand-in provider that answers and remembers what it was asked."""
    def __init__(self, label, answer="ok"):
        self.label, self.answer, self.calls = label, answer, []

    def complete(self, system, messages, tools, model=None, max_tokens=None):
        self.calls.append({"tools": list(tools or [])})
        return self.answer


class AProviderThatCannotAnswerAToolCall(unittest.TestCase):
    def setUp(self):
        fresh()

    def test_it_is_not_asked_when_the_request_carries_tools(self):
        gem = Recording("gemini")
        other = Recording("openrouter", answer="answered by openrouter")
        router = llm.RouterLLM([("gemini", gem), ("openrouter", other)])
        tools = [{"type": "function", "function": {"name": "write_file", "parameters": {}}}]
        self.assertEqual(router.complete("sys", [{"role": "user", "content": "hi"}], tools), "answered by openrouter")
        self.assertEqual(gem.calls, [])                     # never asked: it would only 400
        self.assertEqual(len(other.calls), 1)

    def test_it_is_still_asked_when_the_request_carries_no_tools(self):
        gem = Recording("gemini", answer="classified")
        router = llm.RouterLLM([("gemini", gem)])
        self.assertEqual(router.complete("sys", [{"role": "user", "content": "hi"}], []), "classified")
        self.assertEqual(len(gem.calls), 1)

    def test_the_skip_is_counted_so_it_can_be_seen(self):
        llm._CALLS_BY_OUTCOME.clear()
        gem = Recording("gemini")
        router = llm.RouterLLM([("gemini", gem), ("openrouter", Recording("openrouter"))])
        router.complete("sys", [{"role": "user", "content": "hi"}], [{"type": "function", "function": {"name": "x"}}])
        self.assertGreaterEqual(llm.calls_by_outcome().get("skipped_no_tools", 0), 1)

class AClosureNamesTheModelItWasAbout(unittest.TestCase):
    """A 402 earned by a paid model must not close the provider for a free one.

    On 19 Dec the office switched its model to three :free ones and could not reach any of them: the provider was
    still closed for the day by a 402 that had named a paid model. A free route that looks broken is worse than no
    free route, because nobody looks for the money question again.
    """

    def setUp(self):
        fresh()
        from office import llm as _llm
        with _llm._SPENT_LOCK:
            _llm._EXHAUSTED.clear()

    def test_a_closure_for_one_model_does_not_close_another(self):
        from office import llm as _llm
        _llm.exhaust("openrouter", "provider 402", "insufficient credits", model="openai/gpt-oss-120b")
        self.assertIsNotNone(_llm.exhausted("openrouter", "openai/gpt-oss-120b"))
        self.assertIsNone(_llm.exhausted("openrouter", "z-ai/glm-5.3:free"))

    def test_a_closure_with_no_model_still_closes_the_provider(self):
        from office import llm as _llm
        _llm.exhaust("groq", "provider daily limit", "per day")
        self.assertIsNotNone(_llm.exhausted("groq", "llama-3.3-70b-versatile"))
    def test_a_legacy_402_closure_does_not_block_a_free_model(self):
        """A closure recorded before the model was part of the record still says "no credit", and a free model
        needs none. Observed 19 Dec: a paid-model 402 from the morning kept every :free model closed all day."""
        from office import llm as _llm
        with _llm._SPENT_LOCK:
            _llm._EXHAUSTED[("openrouter", _llm._day())] = {"reason": "provider 402", "at": 0, "detail": ""}
        self.assertIsNone(_llm.exhausted("openrouter", "z-ai/glm-5.3:free"))
        self.assertIsNotNone(_llm.exhausted("openrouter", "openai/gpt-oss-120b"))
