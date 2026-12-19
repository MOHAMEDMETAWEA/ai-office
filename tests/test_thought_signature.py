"""The field a provider stamps beside a tool call has to go back with it.

Gemini's OpenAI-compatible endpoint refuses the second turn of a tool loop with HTTP 400 "Function call is missing a
thought_signature in functionCall parts". The signature is not inside the call: it arrives beside it, in the
response's extra_content, and the client has to keep it on the assistant message it appends to the history. The
client rebuilt every tool call from the four fields it understood and dropped the rest, which is why this provider
could not serve the agent loop at all and was scoped out of tool calls. This fake provider behaves exactly like
Gemini: it returns a signature, and it refuses the next request when that signature is not sent back.
"""
import json
import unittest

from office import llm
from tests.helpers import fresh, FakeOpenRouter


def gemini_turn(body):
    """What Gemini does: refuse a tool result whose call lost its signature, otherwise answer."""
    for m in body.get("messages") or []:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            sig = ((m["tool_calls"][0].get("extra_content") or {}).get("google") or {}).get("thought_signature")
            if not sig:
                return (400, {"error": {"message": "Function call is missing a thought_signature in functionCall parts"}})
            return (200, {"choices": [{"message": {"role": "assistant", "content": "تم", "tool_calls": None},
                                       "finish_reason": "stop"}], "usage": {"prompt_tokens": 20, "completion_tokens": 4}})
    call = {"id": "call_sig", "type": "function",
            "function": {"name": "write_file", "arguments": json.dumps({"name": "x.docx"})},
            "extra_content": {"google": {"thought_signature": "sig-abc123"}}}
    return (200, {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [call]},
                               "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 20, "completion_tokens": 4}})


class TheSignatureSurvivesTheRoundTrip(unittest.TestCase):
    def setUp(self):
        fresh()
        self.fake = FakeOpenRouter(gemini_turn)
        self.client = llm.OpenAICompatLLM(self.fake.url, "test-key", "gemini-3.8-flash", "gemini")
        self.tools = [{"name": "write_file", "description": "write a file", "input_schema": {"type": "object"}}]

    def tearDown(self):
        self.fake.close()

    def test_a_tool_loop_completes_against_a_provider_that_demands_a_signature(self):
        first = self.client.complete("sys", [{"role": "user", "content": "اكتب ملف"}], self.tools, None)
        use = [b for b in first.blocks if b.type == "tool_use"]
        self.assertEqual(len(use), 1, "the fake provider's tool call did not reach the caller")
        # The assistant turn is appended verbatim, exactly as the office does it, then the tool's result.
        messages = [{"role": "user", "content": "اكتب ملف"},
                    {"role": "assistant", "content": first.raw_content},
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use[0].id, "content": "ok"}]}]
        second = self.client.complete("sys", messages, self.tools, None)
        self.assertTrue(any(b.type == "text" and b.text for b in second.blocks),
                        "the second turn was refused: the thought_signature did not survive")
        sent = [r for r in self.fake.requests if r.get("method") == "POST"][-1]["body"]
        assistant = [m for m in sent["messages"] if m.get("role") == "assistant" and m.get("tool_calls")][0]
        self.assertEqual(assistant["tool_calls"][0]["extra_content"]["google"]["thought_signature"], "sig-abc123")


if __name__ == "__main__":
    unittest.main()
