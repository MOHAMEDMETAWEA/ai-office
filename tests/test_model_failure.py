"""What the customer sees when the model itself does not answer.

Two things were wrong from the customer's side and both are checked here the way they happen, by failing the model
call: the report carried the provider's own words and its link inviting them to add credits, and the goal that never
planned still spent the free plan's only goal for the day.
"""
import unittest
from office import evals, llm, orchestrator, server
from tests.helpers import fresh


class QuotaLLM:
    """Answers the classification call like the stand-in, then fails the planning call the way a spent quota does."""
    def complete(self, system, messages, tools, model, max_tokens=None):
        prompt = next((m["content"] for m in reversed(messages) if m["role"] == "user" and isinstance(m["content"], str)), "")
        if "INTENT" in prompt:
            return llm.MockLLM().complete(system, messages, tools, model, max_tokens)
        raise llm.LLMError('HTTP 429 rate limited: {"error":{"message":"Rate limit exceeded: free-models-per-day. '
                           'Add 10 credits to unlock 1000 free model requests per day"}}', fallback=True)


class ModelFailure(unittest.TestCase):
    def setUp(self): fresh()

    def test_a_spent_quota_queues_the_goal_and_says_the_provider_is_out_for_today(self):
        """A provider out for the day is not a failure: the goal waits in the queue and the sentence says so.

        What must not come back is the promise this morning removed - "it will continue" over a goal that nothing
        continues. Here drain_queue really does start it, so the sentence is true, and the state says queued so a
        person can see it is waiting rather than working."""
        g = orchestrator.run_goal("Write a launch plan for a small coffee brand", QuotaLLM())
        self.assertEqual(g["status"], "queued")
        self.assertIn("out for today", g["report"])
        self.assertIn("saved in the queue", g["report"])
        self.assertIn("nothing for you to do", g["report"])
        for leak in ("credits", "429", "OpenRouter", "rate limited"):
            self.assertNotIn(leak, g["report"])
        self.assertEqual(server.goals_started_today(), 0)      # nothing was planned, so the day is not spent

    def test_the_provider_remaining_count_is_read_and_exposed(self):
        llm.PROVIDER_CALLS_LEFT = None
        self.assertIsNone(evals.metrics()["provider_calls_left"])
        self.assertEqual(llm._left_from({"x-ratelimit-remaining": "0"}), 0)
        self.assertIsNone(llm._left_from({}))
        llm._set_provider_left(0)
        self.assertEqual(evals.metrics()["provider_calls_left"], 0)   # the header shows 0, not a number of ours
        llm.PROVIDER_CALLS_LEFT = None
