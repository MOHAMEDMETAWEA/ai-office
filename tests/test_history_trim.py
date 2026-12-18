"""Old tool output stops being resent; the newest results are kept whole.

Each step used to carry every tool result that came before it, so a task that read a skill, a web page and a file
paid for all three again on every later call. The trim keeps the newest results intact and cuts older ones to their
first 300 characters, which is where a file name, an id or a status line lives.
"""
import unittest
from office import agents, config


def history(n_big, size=2500):
    msgs = [{"role": "user", "content": "Task: write the plan"}]
    for i in range(n_big):
        msgs.append({"role": "assistant", "content": f"calling tool {i}"})
        msgs.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": f"t{i}", "content": "x" * size}]})
    return msgs


class Trim(unittest.TestCase):
    def test_older_results_are_cut_and_the_newest_are_whole(self):
        msgs = history(6)
        agents._fit_history(msgs)
        results = [b for m in msgs if isinstance(m.get("content"), list) for b in m["content"]]
        self.assertEqual(len(results), 6)                       # every result keeps its place
        self.assertTrue(all(len(str(b["content"])) < 700 for b in results[:-3]), "an old result was resent whole")
        self.assertTrue(all(len(str(b["content"])) > 2000 for b in results[-3:]), "a recent result was cut")

    def test_a_small_history_is_left_alone(self):
        msgs = history(2, size=50)
        before = str(msgs)
        agents._fit_history(msgs)
        self.assertEqual(str(msgs), before)


if __name__ == "__main__":
    unittest.main()
