"""The capacity numbers the plan is quoted from are counted from the tables, not estimated.

A pilot is sold on calls per customer-day, so the two figures behind that sum - what a completed task costs in
provider calls, and how often a task needed a second run - are read here rather than assumed in a spreadsheet.
"""
import time, unittest

from tests import helpers
from office import artefacts, config, db, evals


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

class TheDailyRow(unittest.TestCase):
    """A day of this office in five numbers, counted from the tables.

    "Done" alone hid the difference between a goal that finished and a goal that produced a file and could not be
    proven, so the row separates a clean completion from a goal that merely ended. It is the line that will say
    whether the review fix worked once a review actually runs.
    """

    def setUp(self):
        helpers.fresh()
        self.gm = db.employee_by_role("General Manager")

    def test_a_clean_completion_is_counted_and_a_partial_one_is_not(self):
        good = db.create_goal("اكتب نصائح في ملف Word")
        t = db.create_task(good, "Draft", "write", self.gm["id"], self.gm["id"])
        artefacts.write(t["id"], "tips.docx", "نصيحة")
        db.update_task(t["id"], "done", "wrote it")
        db.update_goal(good, "done", "done")

        partial = db.create_goal("هدف تاني")
        t2 = db.create_task(partial, "Review", "review", self.gm["id"], self.gm["id"])
        db.update_task(t2["id"], "unproven", "ran, no proof")
        db.update_goal(partial, "needs_attention", "not proven")

        row = evals.metrics()["today"]
        self.assertEqual(row["goals"], 2)
        self.assertEqual(row["clean_completions"], 1)      # only the goal whose every task finished
        self.assertEqual(row["artefacts"], 1)
        self.assertEqual(row["artefacts_open"], 0)         # the one file belongs to a finished task
        self.assertIn("calls_per_completed_task", row)

    def test_a_file_whose_task_is_still_open_is_counted_as_open(self):
        gid = db.create_goal("هدف")
        t = db.create_task(gid, "Draft", "write", self.gm["id"], self.gm["id"])
        artefacts.write(t["id"], "draft.docx", "مسودة")
        db.update_task(t["id"], "unproven", "ran, no proof")
        row = evals.metrics()["today"]
        self.assertEqual(row["artefacts"], 1)
        self.assertEqual(row["artefacts_open"], 1)

class TheDayIsTheReadersDay(unittest.TestCase):
    """A day compared day by day is the customer's day, not the server's.

    With a UTC boundary, work done between midnight and 2am in Cairo landed in yesterday's row: the first thing
    anyone checking the number in the morning would see is that today's work was missing from today.
    """

    def setUp(self):
        helpers.fresh()
        self.gm = db.employee_by_role("General Manager")
        self._tz = config.TZ
        config.TZ = "Africa/Cairo"

    def tearDown(self):
        config.TZ = self._tz

    def test_midnight_is_midnight_in_cairo(self):
        start = evals.day_start()
        self.assertEqual(time.strftime("%H:%M", time.gmtime(start + 2 * 3600)), "00:00")   # Cairo is UTC+2 in winter
        self.assertLessEqual(start, time.time())

    def test_work_done_just_after_cairo_midnight_belongs_to_today(self):
        gid = db.create_goal("اكتب نصائح في ملف Word")
        db.x("UPDATE goals SET created_at=? WHERE id=?", (evals.day_start() + 1800, gid))   # 00:30 in Cairo
        row = evals.metrics()["today"]
        self.assertEqual(row["goals"], 1)

    def test_work_done_before_cairo_midnight_belongs_to_yesterday(self):
        gid = db.create_goal("هدف امبارح")
        db.x("UPDATE goals SET created_at=? WHERE id=?", (evals.day_start() - 1800, gid))   # 23:30 the night before
        row = evals.metrics()["today"]
        self.assertEqual(row["goals"], 0)

class TheRowComparedDayToDay(unittest.TestCase):
    """Goals asked for, goals that finished, what a finished goal cost, and who refused.

    The row is what tomorrow compares against: without it every morning re-derives the same numbers by hand, and a
    provider that refused all day looks exactly like a quiet one.
    """

    def setUp(self):
        helpers.fresh()
        self.gm = db.employee_by_role("General Manager")

    def test_it_counts_a_goal_that_finished_and_the_calls_it_took(self):
        gid = db.create_goal("اكتب نصائح في ملف Word")
        t = db.create_task(gid, "Draft", "write", self.gm["id"], self.gm["id"])
        artefacts.write(t["id"], "tips.docx", "نصيحة")
        db.update_task(t["id"], "done", "wrote it")
        db.update_goal(gid, "done", "done")
        db.log_run("run1", self.gm["id"], t["id"], gid, 4, 100, 50, "ok")
        row = evals.metrics()["today"]
        self.assertEqual(row["goals_started"], 1)
        self.assertEqual(row["goals_completed"], 1)
        self.assertEqual(row["calls_per_completed_goal"], 4.0)
        self.assertEqual(row["clean_completions"], 1)

    def test_refusals_are_counted_per_provider_for_today(self):
        from office import llm
        llm.PROVIDER_ERRORS.clear()
        llm.PROVIDER_ERRORS.append({"ts": int(time.time()), "provider": "groq", "error": "HTTP 429"})
        llm.PROVIDER_ERRORS.append({"ts": int(time.time()), "provider": "groq", "error": "HTTP 429"})
        llm.PROVIDER_ERRORS.append({"ts": int(time.time()), "provider": "gemini", "error": "HTTP 400"})
        row = evals.metrics()["today"]
        self.assertEqual(row["refusals_by_provider"].get("groq"), 2)
        self.assertEqual(row["refusals_by_provider"].get("gemini"), 1)
        llm.PROVIDER_ERRORS.clear()
    def test_refusals_survive_a_restart(self):
        """The counters lived in memory, so every deploy made the day read "no refusals". This is the database row."""
        from office import llm
        db.log_refusal("groq", "rate limited", "HTTP 429")
        db.log_refusal("groq", "rate limited", "HTTP 429")
        db.log_refusal("gemini", "bad request", "HTTP 400")
        llm.PROVIDER_ERRORS.clear()                      # what a restart leaves behind
        row = evals.metrics()["today"]
        self.assertEqual(row["refusals_by_provider"].get("groq"), 2)
        self.assertEqual(row["refusals_by_provider"].get("gemini"), 1)
    def test_the_daily_ceiling_is_reported_beside_the_spend(self):
        """A ceiling nobody can see is how a self-imposed stop read as a provider refusal for a whole morning."""
        from office import llm
        real = llm.provider_report
        llm.provider_report = lambda: [{"provider": "openrouter", "spent_today": 50, "daily": 50},
                                       {"provider": "groq", "spent_today": 37, "daily": 1000}]
        try:
            calls = evals.metrics()["today"]["provider_calls"]
            self.assertEqual(calls["openrouter"], {"spent": 50, "daily": 50})
            self.assertEqual(calls["groq"], {"spent": 37, "daily": 1000})
        finally:
            llm.provider_report = real
