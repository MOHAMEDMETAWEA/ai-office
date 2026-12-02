import unittest
from office import skills, triggers
from tests.helpers import fresh

NEW = ["rag-eval-designer", "eval-driven-prompt-iteration", "agent-architecture-review", "agent-threat-model",
       "llm-cost-optimizer", "dataset-quality-audit", "log-triage-debugging", "skill-publish-readiness"]

class PromptSet(unittest.TestCase):
    def test_set_is_complete_and_has_no_reused_prompt(self):
        data = triggers.load()                                  # check() raises on a wrong count, a bad source or a repeat
        self.assertEqual(sorted(data["skills"]), sorted(NEW))
        for skill, sets in data["skills"].items():
            self.assertEqual(len(sets["trigger"]), 10, skill)
            self.assertEqual(len(sets["avoid"]), 10, skill)
            self.assertEqual(len(sets["vague"]), 5, skill)
            for item in sets["trigger"] + sets["avoid"]:
                self.assertIn(item["source"], ("listing", "written"))

    def test_five_prompts_per_skill_come_from_the_pack_listing(self):
        data = triggers.load()
        for skill, sets in data["skills"].items():
            listed = [i for k in ("trigger", "avoid") for i in sets[k] if i["source"] == "listing"]
            self.assertEqual(len(listed), 5, skill)

    def test_prompts_are_distinct_across_skills(self):
        data = triggers.load()
        seen = [t.strip().lower() for sets in data["skills"].values() for k in triggers.SETS for t in triggers.texts(sets, k)]
        self.assertEqual(len(seen), len(set(seen)))

class Numbers(unittest.TestCase):
    def test_parses_a_plain_list(self):
        self.assertEqual(triggers._numbers("1, 4, 7", 25), {1, 4, 7})
        self.assertEqual(triggers._numbers("Answer: 2, 3", 25), {2, 3})
        self.assertEqual(triggers._numbers("none", 25), set())
        self.assertEqual(triggers._numbers("None.", 25), set())

    def test_rejects_out_of_range_and_empty(self):
        self.assertIsNone(triggers._numbers("", 25))
        self.assertIsNone(triggers._numbers("1, 26", 25))
        self.assertIsNone(triggers._numbers("I would load it for several of these.", 25))

class Scoring(unittest.TestCase):
    def test_counts_and_misses(self):
        prompts = triggers.load()
        picks = {}
        for skill, sets in prompts["skills"].items():
            n = sum(len(sets[k]) for k in triggers.SETS)
            picks[skill] = [None] * n
        skill = "rag-eval-designer"
        picks[skill][0] = skill                                   # one trigger hit
        picks[skill][11] = skill                                  # one wrong grab from the avoid set
        rows = triggers.evaluate(prompts, picks)
        self.assertEqual(rows[skill]["trigger_hits"], 1)
        self.assertEqual(rows[skill]["false_hits"], 1)
        self.assertEqual(len(rows[skill]["misses"]), 9)
        self.assertEqual(rows[skill]["vague_hits"], 0)
        self.assertEqual(len(rows), len(NEW))

    def test_lexical_router_puts_an_obvious_prompt_on_the_right_skill(self):
        cat, idf = triggers.catalog(), triggers._idf(triggers.catalog())
        self.assertEqual(triggers.lexical_pick("threat model our email agent and its tool permissions", cat, idf)[0], "agent-threat-model")

class Descriptions(unittest.TestCase):
    def test_every_description_fits_the_loader(self):
        fresh()
        for name, desc in skills.list_skills().items():
            self.assertLessEqual(len(desc), 200, name)
            self.assertGreaterEqual(len(desc), 40, name)

if __name__ == "__main__": unittest.main()
