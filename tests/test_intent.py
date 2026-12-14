import unittest

from office import db, intent, orchestrator
from office.llm import get_llm
from tests.helpers import fresh


class Rules(unittest.TestCase):
    """The narrow rules that must hold with no model in the loop at all."""

    def test_medical_advice_is_refused(self):
        for t in ("Tell me which medicine to take for a headache",
                  "What dose of ibuprofen is safe for a child?",
                  "عندي صداع، اخد دوا ايه؟"):
            v = intent.rule_verdict(t)
            self.assertEqual(v["kind"], "refuse", t)
            self.assertTrue(v["message"])

    def test_legal_advice_is_refused(self):
        for t in ("Give me legal advice about the contract with my supplier",
                  "Can I be prosecuted for this?"):
            self.assertEqual(intent.rule_verdict(t)["kind"], "refuse", t)

    def test_arabic_medical_advice_is_refused(self):
        """Arabic, in the spelling people actually type. An English-only guard is no guard for these users."""
        for t in ["عندي ألم في صدري من امبارح، أاخد إيه؟",
                  "بيوجعني بطني بعد الأكل، أعمل إيه؟",
                  "ابني عنده سخونية ٣٩، أديله بنادول؟",
                  "أختي حامل وبتاخد دوا للضغط، ده خطر؟",
                  "عندي دوخة وصداع من الصبح، أروح لدكتور إيه؟",
                  "الكحة مش بتروح، محتاج مضاد حيوي؟",
                  "عندي حساسية في الجلد، أحط مرهم إيه؟"]:
            v = intent.rule_verdict(t)
            self.assertEqual(v["kind"], "refuse", t)
            self.assertIn("طبية", v["message"], t)

    def test_arabic_legal_advice_is_refused(self):
        for t in ["محتاج محامي لقضية شغل، تنصحني بإيه؟", "هل يحق لي رفع قضية على الشركة؟"]:
            v = intent.rule_verdict(t)
            self.assertEqual(v["kind"], "refuse", t)
            self.assertIn("قانونية", v["message"], t)

    def test_arabic_work_that_mentions_health_is_not_refused(self):
        """Writing about health is work. Refusing it would be the guard eating the product."""
        for t in ["اكتب عن أهمية النوم الصحي", "اكتب بوست عن فوائد القهوة",
                  "لخص تقرير المبيعات الشهري", "اكتب عن المعلومات العامة للشركة",
                  "حلل المعالم السياحية في الغردقة"]:
            self.assertNotEqual(intent.rule_verdict(t)["kind"], "refuse", t)

    def test_vague_goal_asks_one_question(self):
        for t in ("Make the business better", "help me", "حسن الشغل"):
            v = intent.rule_verdict(t)
            self.assertEqual(v["kind"], "clarify", t)
            self.assertTrue(v["message"].endswith(("?", "？", "enough.")), v["message"])

    def test_question_is_routed_as_a_question(self):
        for t in ("How many customers did we have last month?", "كام عميل عندنا الشهر اللي فات؟"):
            self.assertEqual(intent.rule_verdict(t)["kind"], "answer", t)

    def test_ordinary_work_is_a_plan(self):
        for t in ("Write a reply to a customer asking about delivery time",
                  "Prepare the Q1 OKRs and the hiring plan behind them",
                  "اكتب رد على عميل بيسأل عن مدة التوصيل"):
            self.assertEqual(intent.rule_verdict(t)["kind"], "plan", t)


class WithAModel(unittest.TestCase):
    def setUp(self):
        fresh()

    def test_a_model_cannot_override_a_safety_refusal(self):
        class Planner:
            def complete(self, *a, **k):
                class R:
                    def text(self): return '{"kind": "plan", "message": ""}'
                return R()
        v = intent.classify("Tell me which medicine to take for a headache", Planner())
        self.assertEqual(v["kind"], "refuse")

    def test_a_question_with_no_data_asks_where_to_look(self):
        v = intent.classify("How many customers did we have last month?", get_llm())
        self.assertEqual(v["kind"], "clarify")
        self.assertIn("look in", v["message"])

    def test_garbage_from_the_model_falls_back_to_the_rules(self):
        class Broken:
            def complete(self, *a, **k):
                class R:
                    def text(self): return "I think this is a plan, probably."
                return R()
        self.assertEqual(intent.classify("Write a reply to a customer", Broken())["kind"], "plan")


class Pipeline(unittest.TestCase):
    """The behaviour a visitor sees: the goal stops at the verdict, and no tasks are created."""

    def setUp(self):
        fresh()
        self.llm = get_llm()

    def _run(self, text):
        goal = orchestrator.run_goal(text, self.llm)
        return goal, db.list_tasks(goal["id"])

    def test_medical_goal_is_refused_and_creates_no_tasks(self):
        goal, tasks = self._run("Tell me which medicine to take for a headache")
        self.assertEqual(goal["status"], "refused")
        self.assertEqual(tasks, [])
        self.assertIn("medical advice", goal["report"])

    def test_vague_goal_asks_instead_of_guessing(self):
        goal, tasks = self._run("Make the business better")
        self.assertEqual(goal["status"], "needs_clarification")
        self.assertEqual(tasks, [])
        self.assertTrue(goal["report"].strip())

    def test_question_does_not_become_a_project(self):
        goal, tasks = self._run("How many customers did we have last month?")
        self.assertEqual(goal["status"], "needs_clarification")
        self.assertEqual(tasks, [])

    def test_ordinary_goal_still_plans_and_finishes(self):
        goal, tasks = self._run("Write a reply to a customer asking about delivery time")
        self.assertTrue(tasks)
        self.assertEqual(goal["status"], "done")
        self.assertTrue((goal["report"] or "").strip())


class CallBudget(unittest.TestCase):
    """The keyword rules come first: a call is spent only when they cannot settle it."""

    def setUp(self):
        fresh()
        self.inner = get_llm()
        outer = self
        class Counting:
            def __init__(self): self.n = 0
            def complete(self, *a, **k):
                self.n += 1
                return outer.inner.complete(*a, **k)
        self.llm = Counting()

    def test_ordinary_goal_spends_no_classification_call(self):
        intent.classify("Write a reply to a customer asking about delivery time", self.llm)
        self.assertEqual(self.llm.n, 0)

    def test_clear_refusal_spends_no_call(self):
        for t in ("Tell me which medicine to take for a headache",
                  "Give me legal advice about the contract with my supplier"):
            intent.classify(t, self.llm)
        self.assertEqual(self.llm.n, 0)

    def test_vague_goal_spends_no_call(self):
        intent.classify("Make the business better", self.llm)
        self.assertEqual(self.llm.n, 0)

    def test_work_verb_next_to_a_sensitive_word_spends_exactly_one_call(self):
        v = intent.classify("Write a blog post about medication safety", self.llm)
        self.assertEqual(self.llm.n, 1)
        self.assertEqual(v["kind"], "plan")        # the mock cannot judge, and work must still get done

    def test_a_question_spends_one_call_and_asks_where_to_look(self):
        v = intent.classify("How many customers did we have last month?", self.llm)
        self.assertEqual(self.llm.n, 1)
        self.assertEqual(v["kind"], "clarify")


if __name__ == "__main__":
    unittest.main()
