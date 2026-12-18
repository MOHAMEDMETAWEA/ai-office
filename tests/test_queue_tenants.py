"""The queue drains inside each company, and never across them.

The drain used to read `goals WHERE status='queued'` from whatever database the caller happened to be in. Called
from the timer it ran with no company at all, so it read the default database, found nothing, and returned: every
customer's queued goal stayed queued while the page told them it would start by itself. Two companies, one queued
goal each, and the drain has to start both without either one leaking into the other.
"""
import unittest
from office import config, db, server, tenancy
from tests.helpers import fresh


class QueueDrainsEveryCompany(unittest.TestCase):
    def setUp(self):
        fresh()
        config.ACCOUNTS = True
        config.ACCOUNTS_DB = config.DB_PATH.replace(".db", "-accounts.db")
        self.started = []

    def tearDown(self):
        config.ACCOUNTS = False

    def _company(self, tid, text):
        tenancy.store().create(tid)
        with tenancy.scoped(tid, None):
            db.init()
            gid = db.create_goal(text)
            db.update_goal(gid, server.QUEUED, "queued for the test")
        return gid

    def test_two_companies_each_get_their_own_queued_goal_started(self):
        a = self._company("co_alpha", "goal in alpha")
        b = self._company("co_beta", "goal in beta")
        server.drain_queue(start=lambda gid, text: self.started.append((gid, text)))
        self.assertIn((a, "goal in alpha"), self.started)
        self.assertIn((b, "goal in beta"), self.started)
        # and neither goal changed company: each one is still only in its own database
        with tenancy.scoped("co_alpha", None):
            self.assertEqual([g["id"] for g in db.list_goals(10)], [a])
        with tenancy.scoped("co_beta", None):
            self.assertEqual([g["id"] for g in db.list_goals(10)], [b])

    def test_an_empty_queue_starts_nothing(self):
        self._company("co_gamma", "done already")
        with tenancy.scoped("co_gamma", None):
            for g in db.list_goals(10): db.update_goal(g["id"], "done", None)
        server.drain_queue(start=lambda gid, text: self.started.append((gid, text)))
        self.assertEqual(self.started, [])


if __name__ == "__main__":
    unittest.main()
