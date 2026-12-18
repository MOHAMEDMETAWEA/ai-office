"""A busy office queues the goal; a broken office fails it. The sentence and the state have to agree.

The old code set the goal to failed with a message promising it would "pick up where it stopped", while nothing was
queued and nothing restarted it: the product told a person something untrue about its own state.
"""
import time, unittest
from office import config, db, orchestrator, server
from tests.helpers import fresh


class StubLLM:
    def __init__(self, err): self.err = err
    def complete(self, *a, **k): raise RuntimeError(self.err)


class BusyOffice(unittest.TestCase):
    def setUp(self):
        fresh()
        self.gm = db.employee_by_role("General Manager")

    def test_a_rate_limited_office_queues_the_goal(self):
        gid = db.create_goal("اكتب 3 نصائح لتسويق مقهى صغير، في ملف Word.")
        orchestrator.plan_failed(gid, self.gm, "HTTP 429 rate limited (per day)", "اكتب 3 نصائح")
        g = db.get_goal(gid)
        self.assertEqual(g["status"], "queued")
        self.assertIn("الطابور", g["report"])
        self.assertNotIn("هيكمّل من حيث وقف", g["report"])

    def test_a_missing_key_fails_it_and_does_not_queue(self):
        gid = db.create_goal("write three tips")
        orchestrator.plan_failed(gid, self.gm, "HTTP 401 invalid api key", "write three tips")
        g = db.get_goal(gid)
        self.assertEqual(g["status"], "failed")
        self.assertNotIn("queue", (g["report"] or "").lower())

    def test_a_second_refusal_keeps_it_queued_and_names_the_time(self):
        """A counter that has not moved is a wait, not a verdict. Failing on the second refusal turned one
        provider's daily quota into a dead goal: five of ten goals on 18 Dec ended that way at the first step."""
        gid = db.create_goal("اكتب 3 نصائح")
        orchestrator.plan_failed(gid, self.gm, "503 overloaded", "اكتب 3 نصائح")
        orchestrator.plan_failed(gid, self.gm, "503 overloaded", "اكتب 3 نصائح")
        g = db.get_goal(gid)
        self.assertEqual(g["status"], "queued")
        self.assertIn("الطابور", g["report"])
        self.assertIn("اتخصمت", g["report"])
        self.assertGreater(orchestrator.goal_resume_at(gid), time.time())

    def test_a_daily_refusal_waits_for_the_reset_not_five_minutes(self):
        gid = db.create_goal("اكتب 3 نصائح")
        orchestrator.plan_failed(gid, self.gm, "HTTP 429 rate limited (per day)", "اكتب 3 نصائح")
        self.assertEqual(db.get_goal(gid)["status"], "queued")
        self.assertGreater(orchestrator.goal_resume_at(gid), time.time() + 3600)

    def test_the_drain_waits_for_the_time_the_sentence_named(self):
        gid = db.create_goal("اكتب 3 نصائح")
        orchestrator.plan_failed(gid, self.gm, "503 overloaded", "اكتب 3 نصائح")
        started = []
        self.assertEqual(server.drain_queue(start=lambda g, t: started.append(g)), [])
        self.assertEqual(started, [])
        db.meta_put(f"resume_goal:{gid}", "0")          # the named time has come
        self.assertEqual(server.drain_queue(start=lambda g, t: started.append(g)), [gid])
        self.assertEqual(started, [gid])


if __name__ == "__main__":
    unittest.main()
