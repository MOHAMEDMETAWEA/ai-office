"""A reset must not be spent on the backlog before anyone asks for anything.

On 19 Dec the chain closed at 11:29 and thirty-four tasks parked until 00:15. Every one of them would have woken at
the same minute, and with a fresh allowance of about sixty-three calls between the three legs, the first handful would
have spent the day before a single new goal was asked for. Two limits now: a few tasks per drain, and a day's expiry
so a task that waited a day becomes a decision the owner can see instead of a row that sits there.
"""
import time
import unittest

from office import db, orchestrator
from tests.helpers import fresh


class TheBacklog(unittest.TestCase):
    def setUp(self):
        fresh()
        self.gm = db.employee_by_role("General Manager")

    def _parked(self, n):
        ids = []
        gid = db.create_goal("اكتب 3 نصائح في ملف Word")
        for i in range(n):
            t = db.create_task(gid, f"Task {i}", "write something", self.gm["id"], self.gm["id"])
            db.update_task(t["id"], "waiting", "waiting for the provider")
            db.meta_put(f"resume:{t['id']}", str(int(time.time() - 5)))
            ids.append(t["id"])
        return ids

    def test_only_a_few_parked_tasks_start_per_drain(self):
        self._parked(6)
        started = orchestrator.resume_waiting()
        self.assertLessEqual(len(started), orchestrator.RESUME_PER_TICK, started)
        self.assertGreaterEqual(len(db.q("SELECT id FROM tasks WHERE status='waiting'")), 6 - len(started))

    def test_a_task_that_waited_a_day_becomes_a_visible_decision(self):
        ids = self._parked(1)
        # The row's own clock is what the drain reads, so the test moves it back a day.
        db.x("UPDATE tasks SET updated_at=? WHERE id=?", (time.time() - orchestrator.WAIT_EXPIRES - 60, ids[0]))
        started = orchestrator.resume_waiting()
        self.assertEqual(started, [])
        t = db.get_task(ids[0])
        self.assertEqual(t["status"], "blocked")
        self.assertIn("24", t["output"])


if __name__ == "__main__":
    unittest.main()
