"""A goal asked twice with the same words is planned once.

The demo's goals are asked again and again - the owner testing, a visitor trying the same example - and every one of
them paid for a fresh plan. The plan for the same words, with the same team, is the same plan, so the second one is
read from the store instead of bought. What must not happen is a cache that hides a broken planner: the stored plan
is written only after it produced tasks, and a plan that produced none is never stored.
"""
import json
import unittest

from office import db, llm, orchestrator
from tests.helpers import fresh


def planner(answer, calls):
    def handler(system, messages):
        calls.append(system)
        return llm.LLMResponse([llm.Block("text", text=answer)], "end_turn", 900, 90,
                               [{"type": "text", "text": answer}])
    return llm.ScriptedLLM(handler)


PLAN = json.dumps({"tasks": [{"owner": "Copywriter", "title": "Draft the tips",
                              "description": "Write three Arabic tips with an acceptance criterion for each."}]})


class ARepeatedGoal(unittest.TestCase):
    def setUp(self):
        fresh()

    def test_the_second_identical_goal_is_answered_from_the_store(self):
        gm = db.employee_by_role("General Manager")
        calls = []
        fake = planner(PLAN, calls)
        first_goal = db.create_goal("اكتب 3 نصائح لتسويق مقهى صغير")
        made, _ = orchestrator.plan_once(gm, "اكتب 3 نصائح لتسويق مقهى صغير", fake, first_goal)
        self.assertGreaterEqual(made, 1, "the first plan created no tasks, so there is nothing to cache")
        second_goal = db.create_goal("اكتب 3 نصائح لتسويق مقهى صغير")
        made_again, _ = orchestrator.plan_once(gm, "اكتب 3 نصائح لتسويق مقهى صغير", fake, second_goal)
        self.assertEqual(len(calls), 1, "the second plan was bought from the model instead of read from the store")
        self.assertGreaterEqual(made_again, 1, "the stored plan produced no tasks for the second goal")
        self.assertGreaterEqual(db.plan_cache_hits_since(0), 1)

    def test_a_plan_that_made_nothing_is_not_stored(self):
        gm = db.employee_by_role("General Manager")
        calls = []
        empty = planner(json.dumps({"tasks": [{"owner": "Nobody At All", "title": "x", "description": "y"}]}), calls)
        goal = db.create_goal("خطة فارغة")
        made, _ = orchestrator.plan_once(gm, "خطة فارغة", empty, goal)
        self.assertEqual(made, 0)
        self.assertEqual(db.plan_cache_get(orchestrator.plan_key(gm, "خطة فارغة")), None,
                         "a plan with no tasks was stored, so the second attempt would fail without a model call")

    def test_a_different_goal_is_planned_again(self):
        gm = db.employee_by_role("General Manager")
        calls = []
        fake = planner(PLAN, calls)
        orchestrator.plan_once(gm, "اكتب 3 نصائح", fake, db.create_goal("اكتب 3 نصائح"))
        orchestrator.plan_once(gm, "اكتب 5 نصائح", fake, db.create_goal("اكتب 5 نصائح"))
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
