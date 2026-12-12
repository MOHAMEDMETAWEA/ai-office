"""One process-wide event bus, so the stream itself has to keep the companies apart."""
import unittest

from office import events, tenancy
from tests.helpers import fresh

class EventStreamIsPerCompany(unittest.TestCase):
    """One process-wide bus, so the stream itself has to keep the companies apart. A subscriber asking for
    one company is never handed another's event, and an event with no company reaches no scoped subscriber."""

    def setUp(self):
        from tests.helpers import fresh
        from office import events
        fresh(); self.events = events; events.clear()

    def tearDown(self): self.events.clear()

    def test_a_subscriber_sees_only_its_own_company(self):
        from office import tenancy
        got = {"co_a": [], "co_b": []}
        self.events.subscribe(got["co_a"].append, "co_a")
        self.events.subscribe(got["co_b"].append, "co_b")
        with tenancy.scoped("co_a", "usr_a"): self.events.emit("task_created", task={"title": "A's work"})
        with tenancy.scoped("co_b", "usr_b"): self.events.emit("task_created", task={"title": "B's work"})
        self.assertEqual([e["task"]["title"] for e in got["co_a"]], ["A's work"])
        self.assertEqual([e["task"]["title"] for e in got["co_b"]], ["B's work"])

    def test_an_event_with_no_company_reaches_no_scoped_subscriber(self):
        from office import tenancy
        seen = []
        self.events.subscribe(seen.append, "co_a")
        self.events.emit("reset")                      # emitted outside any company context
        self.assertEqual(seen, [])
        self.assertEqual(self.events.recent("co_a"), [])

    def test_replay_is_scoped_too(self):
        from office import tenancy
        with tenancy.scoped("co_a", None): self.events.emit("report")
        with tenancy.scoped("co_b", None): self.events.emit("report")
        self.assertEqual([e["tenant"] for e in self.events.recent("co_a")], ["co_a"])
        self.assertEqual(len(self.events.recent(self.events.ANY)), 2)

if __name__ == "__main__": unittest.main()
