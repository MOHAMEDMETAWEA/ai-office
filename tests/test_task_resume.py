"""A task that stopped because the whole chain refused parks with a resume time, and comes back by itself.

On a free tier the chain is out for most of the day, so a task that ends blocked is a product that never finishes
anything. The task parks instead: it records when it will try again, the office resumes it without a click, and a
task whose file already exists is finished rather than redone.
"""
import time, unittest
from tests.helpers import fresh
from office import db, orchestrator


class Resume(unittest.TestCase):
    def setUp(self):
        fresh()
        gm = db.employee_by_role("General Manager")
        self.goal = db.create_goal("اكتب 3 نصائح لمقهى صغير")
        self.task = db.create_task(self.goal, "Tips", "Three tips", gm["id"], gm["id"])["id"]

    def test_a_chain_refusal_parks_the_task_with_a_resume_time(self):
        self.assertTrue(orchestrator._chain_refused(
            "LLMError: the model is busy right now: every provider in the chain refused this request"))
        at = orchestrator._resume_at()
        self.assertGreater(at, time.time())
        self.assertLess(at - time.time(), 26 * 3600, "a daily counter is not asked again within the hour")

    def test_the_waiting_sentence_tells_the_person_when_it_comes_back(self):
        at = orchestrator._resume_at()
        for lang, text in (("ar", orchestrator._waiting_text({"title": "اكتب نصائح"}, at)),
                           ("en", orchestrator._waiting_text({"title": "Write tips"}, at))):
            self.assertIn(time.strftime("%Y-%m-%d %H:%M", time.localtime(at)), text,
                          f"the {lang} sentence does not say when it resumes")

    def test_resume_leaves_a_future_task_alone(self):
        db.update_task(self.task, "waiting")
        db.meta_put(f"resume:{self.task}", str(int(time.time() + 3600)))
        self.assertEqual(orchestrator.resume_waiting(start=None), [])
        self.assertEqual(db.get_task(self.task)["status"], "waiting")


if __name__ == "__main__":
    unittest.main()
