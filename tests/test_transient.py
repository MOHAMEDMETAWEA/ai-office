"""A dropped connection is a blink, not a verdict.

On 19 Dec a review task reached in_progress and died on "LLMError: network error: The read operation timed out",
and it went straight to `blocked` - the same terminal state a provider refusal used to end a goal with. The customer
saw a product that cannot review a document when in fact the connection dropped. The rule now: a transient class
gets a short backoff with a stored attempt count, and only an exhausted count blocks.
"""
import time, unittest
from office import db, orchestrator
from tests.helpers import fresh


class TransientLLM:
    """Fails the way a dropped connection does, in the provider's own words."""
    def __init__(self, message): self.message = message
    def complete(self, *a, **k):
        from office import llm
        raise llm.LLMError(self.message, fallback=False)


class ATransientFailureComesBack(unittest.TestCase):
    def setUp(self):
        fresh()
        self.gm = db.employee_by_role("General Manager")

    def _task(self):
        gid = db.create_goal("اكتب 3 نصائح في ملف Word، وبعدها راجع الملف")
        t = db.create_task(gid, "Validate Word File Readability", "open the file and read it back", self.gm["id"], self.gm["id"])
        db.update_task(t["id"], "backlog")
        return t["id"]

    def test_the_literal_timeout_string_is_classified_as_transient(self):
        self.assertTrue(orchestrator._transient("LLMError: network error: The read operation timed out"))
        self.assertTrue(orchestrator._transient("Connection reset by peer"))
        self.assertTrue(orchestrator._transient("HTTP 503 service unavailable"))
        self.assertFalse(orchestrator._transient("HTTP 429 rate limited: per day"))
        self.assertFalse(orchestrator._transient("the office wrote an empty file"))

    def test_a_task_that_times_out_waits_with_a_time_instead_of_blocking(self):
        tid = self._task()
        orchestrator.work_task(db.get_task(tid), TransientLLM("network error: The read operation timed out"))
        t = db.get_task(tid)
        self.assertEqual(t["status"], "waiting")
        self.assertNotIn("00:15", t["output"])
        at = float((db.q1("SELECT v FROM meta WHERE k=?", (f"resume:{tid}",)) or {}).get("v") or 0)
        self.assertGreater(at, time.time())
        self.assertLess(at, time.time() + 600)            # minutes, not tomorrow
        self.assertEqual(orchestrator._transient_tries(tid), 1)

    def test_an_exhausted_count_blocks_and_says_so(self):
        tid = self._task()
        for _ in range(orchestrator.TRANSIENT_TRIES):
            orchestrator.work_task(db.get_task(tid), TransientLLM("network error: The read operation timed out"))
            if db.get_task(tid)["status"] != "waiting":
                break
            db.meta_put(f"resume:{tid}", "0")             # the backoff has elapsed
        orchestrator.work_task(db.get_task(tid), TransientLLM("network error: The read operation timed out"))
        self.assertEqual(db.get_task(tid)["status"], "blocked")
