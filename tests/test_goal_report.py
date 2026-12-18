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
