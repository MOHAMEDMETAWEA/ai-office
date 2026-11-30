import os, tempfile, unittest
from office import config, db, orchestrator
from office.llm import MockLLM
from tests.helpers import fresh


class Waves(unittest.TestCase):
    def setUp(self): fresh()

    def test_reviewer_runs_after_makers_and_sees_their_output(self):
        seen = {}
        real = orchestrator.work_task
        def spy(task, llm, context=""):
            seen[task["id"]] = (orchestrator.wave_of(task), context)
            return real(task, llm, context)
        orchestrator.work_task = spy
        try:
            g = orchestrator.run_goal("Launch coffee brand", MockLLM())
        finally:
            orchestrator.work_task = real
        self.assertEqual(g["status"], "done")
        by_wave = {}
        for w, ctx in seen.values(): by_wave.setdefault(w, []).append(ctx)
        self.assertTrue(all(c == "" for c in by_wave.get(0, by_wave.get(1))))  # first wave has no upstream
        if 2 in by_wave: self.assertTrue(all(c for c in by_wave[2]))             # reviewers get upstream work

    def test_dotenv_loader_sets_missing_vars_only(self):
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write('# c\nFOO_TEST_A=1\nFOO_TEST_B="two"\n')
        os.environ["FOO_TEST_B"] = "keep"
        config._load_dotenv(f.name)
        self.assertEqual(os.environ["FOO_TEST_A"], "1"); self.assertEqual(os.environ["FOO_TEST_B"], "keep")
        os.unlink(f.name)


class MeetingFailure(unittest.TestCase):
    def setUp(self): fresh()

    def test_failed_meeting_is_marked_failed_not_running(self):
        from office import meetings
        from office.llm import LLMError
        class Boom:
            def __getattr__(self, n): raise LLMError("HTTP 429 rate limited")
            def complete(self, *a, **k): raise LLMError("HTTP 429 rate limited")
        emps = [e["id"] for e in db.list_employees()[:2]]
        mid = db.create_meeting("t", emps)
        with self.assertRaises(RuntimeError): meetings.run_meeting("t", emps, Boom(), 1, False, mid)
        self.assertEqual(db.get_meeting(mid)["status"], "failed")


if __name__ == "__main__": unittest.main()
