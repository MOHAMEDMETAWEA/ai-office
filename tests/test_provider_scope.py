"""A provider that declares it cannot answer a tool call is skipped, and gemini no longer declares it.

Gemini answered every tool-calling request with HTTP 400 "Function call is missing a thought_signature in
functionCall parts". The fix is not to skip it: the signature is a field beside the call that has to be echoed back,
and the client now keeps it (tests/test_thought_signature.py). This test covers the mechanism that remains for a
provider that genuinely cannot answer tools, and the fact that gemini is not one of them any more - the second leg
is only a leg if it can run the agent loop.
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
        llm.PROVIDERS["plainonly"] = {"base": lambda: "http://x", "key": lambda: "k", "model": lambda: None,
                                      "daily": lambda: 0, "tools": False}
        try:
            plain, other = Recording("plainonly"), Recording("openrouter", answer="answered by openrouter")
            router = llm.RouterLLM([("plainonly", plain), ("openrouter", other)])
            tools = [{"type": "function", "function": {"name": "write_file", "parameters": {}}}]
            self.assertEqual(router.complete("sys", [{"role": "user", "content": "hi"}], tools), "answered by openrouter")
            self.assertEqual(plain.calls, [])                    # never asked: it would only 400
            self.assertEqual(len(other.calls), 1)
        finally:
            llm.PROVIDERS.pop("plainonly", None)

    def test_it_is_still_asked_when_the_request_carries_no_tools(self):
        llm.PROVIDERS["plainonly"] = {"base": lambda: "http://x", "key": lambda: "k", "model": lambda: None,
                                      "daily": lambda: 0, "tools": False}
        try:
            plain = Recording("plainonly", answer="classified")
            router = llm.RouterLLM([("plainonly", plain)])
            self.assertEqual(router.complete("sys", [{"role": "user", "content": "hi"}], []), "classified")
            self.assertEqual(len(plain.calls), 1)
        finally:
            llm.PROVIDERS.pop("plainonly", None)

    def test_gemini_can_answer_a_tool_call_now(self):
        """The scope is gone because the cause is gone: the signature is kept and echoed back."""
        self.assertNotEqual(llm.PROVIDERS.get("gemini", {}).get("tools", True), False)


if __name__ == "__main__":
    unittest.main()
