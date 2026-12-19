"""A goal's report must be written from its own board.

The failure this locks down: every provider refused, the tasks parked themselves as waiting, one of them had
already produced a file - and the goal's report said "the model did not answer, so nothing was planned and nothing
ran". The board and the report disagreed, and the reader believes the report.
"""
import time, unittest
from unittest import mock
from tests.helpers import fresh
from office import db, orchestrator
from office.agents import RunResult


def _goal_with(tasks):
    gid = db.create_goal("اكتب 3 نصائح لتسويق مقهى صغير، في ملف Word.")
    gm = db.employee_by_role("General Manager")
    for title, status, artefact in tasks:
        t = db.create_task(gid, title, title, gm["id"], gm["id"])
        db.update_task(t["id"], "backlog" if status != "done" else "done", "work")
        if artefact:
            db.x("UPDATE tasks SET artefact=? WHERE id=?", (artefact, t["id"]))
    return gid, gm


def _park(t, artefact=None):
    """What work_task does when every provider refuses: the task waits instead of dying."""
    db.update_task(t["id"], "waiting", "parked")
    if artefact: db.x("UPDATE tasks SET artefact=? WHERE id=?", (artefact, t["id"]))


class GoalReportReadsTheBoard(unittest.TestCase):
    def setUp(self): fresh()

    def test_the_report_names_the_file_and_the_waiting_tasks(self):
        gid, gm = _goal_with([("Research", "done", "tips.docx"), ("Review", "backlog", None), ("Write", "backlog", None)])
        for t in db.list_tasks(gid):
            if t["status"] == "backlog": _park(t)
        text = orchestrator.board_report(gid, db.list_tasks(gid), arabic=True)
        self.assertIn("خلصت 1 من 3", text)
        self.assertIn("tips.docx", text)
        self.assertIn("مستنية", text)
        self.assertIn("اتخصمت", text)
        self.assertNotIn("مفيش حاجة اتخطّطت", text)

    def test_a_reviewer_that_could_not_answer_does_not_become_the_report(self):
        gid, gm = _goal_with([("Research", "done", "tips.docx"), ("Review", "waiting", None)])
        failed = RunResult(text=orchestrator.MODEL_FAIL_AR, status="error", steps=0, input_tokens=0, output_tokens=0)
        with mock.patch.object(orchestrator, "_in_company", return_value=_park), \
             mock.patch.object(orchestrator, "run_agent", return_value=failed):
            g = orchestrator.execute_goal(gid, llm=None)
        self.assertIn(g["status"], ("needs_attention", "queued"))  # one done, one waiting
        self.assertIn("tips.docx", g["report"])
        self.assertNotIn("مفيش حاجة اتخطّطت", g["report"])

    def test_every_task_waiting_is_a_queued_goal_that_comes_back_by_itself(self):
        gid, gm = _goal_with([("Research", "waiting", None), ("Write", "waiting", None)])
        failed = RunResult(text=orchestrator.MODEL_FAIL_AR, status="error", steps=0, input_tokens=0, output_tokens=0)
        def park(t):
            _park(t); db.meta_put(f"resume:{t['id']}", str(time.time() + 900))
        with mock.patch.object(orchestrator, "_in_company", return_value=park), \
             mock.patch.object(orchestrator, "run_agent", return_value=failed):
            g = orchestrator.execute_goal(gid, llm=None)
        self.assertEqual(g["status"], "queued")
        self.assertIn("مستنية", g["report"])

    def test_a_reviewer_that_answered_keeps_its_own_words(self):
        gid, gm = _goal_with([("Research", "backlog", None)])
        ok = RunResult(text="التقرير النهائي: الملف جاهز.", status="ok", steps=1, input_tokens=10, output_tokens=5)
        done = lambda t: (db.update_task(t["id"], "done", "work"), db.x("UPDATE tasks SET artefact='tips.docx' WHERE id=?", (t["id"],)))
        with mock.patch.object(orchestrator, "_in_company", return_value=done), \
             mock.patch.object(orchestrator, "run_agent", return_value=ok):
            g = orchestrator.execute_goal(gid, llm=None)
        self.assertIn("التقرير النهائي", g["report"])


if __name__ == "__main__":
    unittest.main()


class TheReportFollowsTheBoard(unittest.TestCase):
    """A task that parks again moves its own resume time; the goal's sentence must move with it."""

    def setUp(self): fresh()

    def test_a_task_that_parks_again_refreshes_the_goal_sentence(self):
        gid, gm = _goal_with([("Research", "backlog", None)])
        t = db.list_tasks(gid)[0]
        db.update_task(t["id"], "waiting", "parked"); db.meta_put(f"resume:{t['id']}", str(int(time.time() + 900)))
        orchestrator._refresh_goal_report(gid)
        first = db.get_goal(gid)
        self.assertEqual(first["status"], "queued")
        # the same task parks again, an hour later, for the next reset
        db.meta_put(f"resume:{t['id']}", str(int(time.time() + 7200)))
        orchestrator._refresh_goal_report(gid)
        second = db.get_goal(gid)
        self.assertNotEqual(first["report"], second["report"], "the sentence kept a time that had already passed")


class AQueuedGoalCannotDisagreeWithItself(unittest.TestCase):
    """The sentence a queued goal shows is derived from the field the drain uses, so they cannot drift apart."""

    def setUp(self): fresh()

    def test_the_text_shows_the_time_the_drain_will_use(self):
        from office import server
        gid = db.create_goal("اكتب 3 نصائح")
        at = time.time() + 1800
        db.meta_put(f"resume_goal:{gid}", str(at))
        db.update_goal(gid, "queued", "نص قديم يقول 00:25")
        g = server.goal_view(db.get_goal(gid))
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
        self.assertIn(when, g["report"])
        self.assertNotIn("00:25", g["report"])
        self.assertEqual(g["resume_at"], int(at))


class TheBoardSaysWhatHappened(unittest.TestCase):
    def setUp(self): fresh()

    def test_a_task_that_ran_and_came_back_unproven_is_not_reported_as_not_having_run(self):
        gid, gm = _goal_with([("Research", "backlog", None), ("Review", "backlog", None)])
        for t in db.list_tasks(gid):
            db.update_task(t["id"], "unproven", "ran, no evidence")
        text = orchestrator.board_report(gid, db.list_tasks(gid), arabic=True)
        self.assertNotIn("مفيش مهمة اشتغلت", text)
        self.assertIn("مهمة اشتغلت", text)

    def test_a_resumed_task_leaves_the_queue_sentence_behind(self):
        gid, gm = _goal_with([("Research", "backlog", None)])
        t = db.list_tasks(gid)[0]
        db.update_task(t["id"], "waiting", "parked")
        db.meta_put(f"resume:{t['id']}", str(int(time.time() - 60)))
        db.update_goal(gid, "queued", "الهدف محفوظ في الطابور وهيرجع لوحده حوالي 00:25")
        started = []
        with mock.patch.object(orchestrator, "work_task",
                               side_effect=lambda task, llm=None, **kw: db.update_task(task["id"], "unproven", "ran")):
            started = orchestrator.resume_waiting(llm=object())
            time.sleep(0.3)                     # the resume runs the task on its own thread
        self.assertIn(t["id"], started)
        g = db.get_goal(gid)
        self.assertNotIn("الطابور", g["report"] or "")
        self.assertEqual(g["status"], "needs_attention")
