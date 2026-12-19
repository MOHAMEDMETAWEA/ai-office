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

class ChainLLM:
    """The router's own final error: the message is the same whether a leg blinked or every leg was closed."""
    def __init__(self, message): self.message = message
    def complete(self, *a, **k):
        from office import llm
        raise llm.LLMError(self.message, fallback=False)


BUSY = "the model is busy right now: every provider in the chain refused this request"


class AChainThatFailedToAnswerIsNotAChainClosedForTheDay(unittest.TestCase):
    """19 Dec: gemini answered 503 "high demand", the other two legs were closed for their own day, and the two
    tasks that hit it were parked until 00:15 - a lost task to anyone watching. The legs' day closures were in the
    same sentence as the blink, and the park time read them instead of the failure that actually happened."""

    def setUp(self):
        fresh()
        self.gm = db.employee_by_role("General Manager")
        from office import llm
        llm.LAST_ERRORS.clear()

    def _task(self):
        gid = db.create_goal("اكتب 3 نصائح في ملف Word، وبعدها راجع الملف")
        t = db.create_task(gid, "Validate Word File Readability", "open the file and read it back", self.gm["id"], self.gm["id"])
        db.update_task(t["id"], "backlog")
        return t["id"]

    def _resume(self, tid):
        return float((db.q1("SELECT v FROM meta WHERE k=?", (f"resume:{tid}",)) or {}).get("v") or 0)

    def test_a_blink_comes_back_in_minutes(self):
        from office import llm
        llm.LAST_ERRORS.append({"ts": int(time.time()), "failures": [
            "gemini: HTTP 503 : UNAVAILABLE high demand",
            "openrouter: closed for today (our counter)",
            "groq: closed for today (provider daily limit)"]})
        tid = self._task()
        orchestrator.work_task(db.get_task(tid), ChainLLM(BUSY))
        t = db.get_task(tid)
        self.assertEqual(t["status"], "waiting")
        self.assertNotIn("00:15", t["output"])
        self.assertLess(self._resume(tid), time.time() + 600)

    def test_every_leg_closed_for_its_own_day_waits_for_the_reset(self):
        """The reset is the providers', not ours: midnight UTC for OpenRouter and Groq, 08:00 UTC for Google.

        This used to assert the literal "00:15", which was Cairo's midnight - 1h45m before the first provider reset,
        so the tasks woke to the same closed legs and spent their retries. The sentence still names a time; the time
        is now at or after the next UTC midnight."""
        import calendar
        from office import llm
        llm.LAST_ERRORS.append({"ts": int(time.time()), "failures": [
            "openrouter: closed for today (our counter)",
            "groq: closed for today (provider daily limit)"]})
        tid = self._task()
        before = time.time()
        orchestrator.work_task(db.get_task(tid), ChainLLM(BUSY))
        t = db.get_task(tid)
        self.assertEqual(t["status"], "waiting")
        at = self._resume(tid)
        self.assertGreater(at, before)
        g = time.gmtime(before)
        next_utc = calendar.timegm((g.tm_year, g.tm_mon, g.tm_mday, 0, 15, 0, 0, 0, 0))
        while next_utc <= before:
            next_utc += 86400
        self.assertAlmostEqual(at, next_utc, delta=120)
        self.assertIn(time.strftime("%Y-%m-%d %H:%M", time.localtime(at)), t["output"])
