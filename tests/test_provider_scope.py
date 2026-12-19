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
