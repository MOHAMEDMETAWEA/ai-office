"""The capacity numbers the plan is quoted from are counted from the tables, not estimated.

A pilot is sold on calls per customer-day, so the two figures behind that sum - what a completed task costs in
provider calls, and how often a task needed a second run - are read here rather than assumed in a spreadsheet.
"""
import unittest

from tests import helpers
from office import db, evals


class Metrics(unittest.TestCase):
    def setUp(self):
        helpers.fresh()

    def test_a_fresh_office_has_no_calls_per_completed_task_yet(self):
        m = evals.metrics()
        self.assertEqual(m["completed_tasks"], 0)
        self.assertEqual(m["reworked_tasks"], 0)
        # None, not 0.0: nothing has been completed, so there is no ratio to quote
        self.assertIsNone(m["calls_per_completed_task"])

    def test_calls_per_completed_task_counts_every_run_the_task_took(self):
        g = db.create_goal("prepare the morning brief")
        t = db.create_task(g, "write the brief", "write it", None, None)["id"]   # create_task returns the row
        db.update_task(t, "done", "the morning brief, long enough to be a real deliverable")
        db.log_run("run-1", None, t, g, 4, 100, 50, "done")
        db.log_run("run-2", None, t, g, 3, 100, 50, "done")   # a rework of the same task
        m = evals.metrics()
        self.assertEqual(m["completed_tasks"], 1)
        self.assertEqual(m["reworked_tasks"], 1)
        self.assertEqual(m["calls_per_completed_task"], 7.0)
