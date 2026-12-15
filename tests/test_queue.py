"""The queue: a goal that cannot start today is kept, and it still runs after a restart.

The promise on the page is "it runs at the reset", so the queue has to be a row rather than a thread - a deploy
happens several times a day here, and a thread does not survive one. These tests read the queue the way a restart
would: everything from the table, nothing from memory.
"""
import unittest

from tests import helpers
from office import db, server


class Queue(unittest.TestCase):
    def setUp(self):
        helpers.fresh()
        self._plan = server.goal_plan
        self._spawn = server.spawn
        self.started = []

    def tearDown(self):
        server.goal_plan = self._plan
        server.spawn = self._spawn

    def _plan_says(self, used, per_day):
        server.goal_plan = lambda: {"plan": "free", "goals_today": used, "goals_per_day": per_day}

    def _start(self, gid, text):
        self.started.append((gid, text))

    def test_a_queued_goal_does_not_spend_the_days_plan(self):
        gid = server.queue_goal("prepare the morning brief", "the plan is spent")
        self.assertEqual(db.get_goal(gid)["status"], "queued")
        self.assertEqual(server.goals_started_today(), 0)
        # once it starts it counts, and only then
        db.update_goal(gid, "in_progress", None)
        self.assertEqual(server.goals_started_today(), 1)

    def test_a_spent_plan_starts_nothing(self):
        server.queue_goal("prepare the morning brief", "the plan is spent")
        self._plan_says(1, 1)
        self.assertEqual(server.drain_queue(start=self._start), [])
        self.assertEqual(self.started, [])

    def test_the_queue_drains_when_the_plan_allows_and_survives_a_restart(self):
        first = server.queue_goal("prepare the morning brief", "the plan is spent")
        second = server.queue_goal("write the launch plan", "the plan is spent")
        # a spent plan: nothing moves, and the rows are still queued - this is the state a restart finds
        self._plan_says(1, 1)
        self.assertEqual(server.drain_queue(start=self._start), [])
        self.assertEqual([g["status"] for g in (db.get_goal(first), db.get_goal(second))], ["queued", "queued"])
        # after the reset the plan has room for one: the oldest queued goal starts, the other keeps waiting
        self._plan_says(0, 1)
        self.assertEqual(server.drain_queue(start=self._start), [first])
        self.assertEqual(self.started, [(first, "prepare the morning brief")])
        self.assertEqual(db.get_goal(first)["status"], "in_progress")
        self.assertEqual(db.get_goal(second)["status"], "queued")
        # the plan is spent again, so the second one waits; nothing is lost and nothing is invented
        self._plan_says(1, 1)
        self.assertEqual(server.drain_queue(start=self._start), [])
        self.assertEqual(db.get_goal(second)["status"], "queued")


if __name__ == "__main__":
    unittest.main()
