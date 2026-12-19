"""A parked task resumes in the company that parked it, not only in the default office.

resume_waiting() reads whatever database is open. The loop that calls it runs outside any request, so with accounts
on it only ever saw the default office: a customer's task said "it resumes by itself around 00:15" and never came
back. The queue drain already walks the companies for this reason; the resume has to walk them too.
"""
import time, unittest
from unittest import mock
from office import config, db, seed, server, tenancy
from tests.helpers import fresh


class ResumeEveryCompany(unittest.TestCase):
    def setUp(self):
        fresh()
        config.ACCOUNTS = True
        config.ACCOUNTS_DB = config.DB_PATH.replace(".db", "-accounts.db")
        self.resumed = []

    def tearDown(self):
        config.ACCOUNTS = False

    def _parked(self, tid, title):
        tenancy.store().create(tid)
        with tenancy.scoped(tid, None):
            db.init()
            seed.seed()
            gm = db.employee_by_role("General Manager")
            gid = db.create_goal(title)
            t = db.create_task(gid, title, title, gm["id"], gm["id"])
            db.update_task(t["id"], "waiting", "parked on the provider")
            db.meta_put(f"resume:{t['id']}", str(time.time() - 60))     # its time has come
        return t["id"]

    def test_a_parked_task_comes_back_in_its_own_company(self):
        a = self._parked("co_alpha", "task in alpha")
        b = self._parked("co_beta", "task in beta")
        seen = []
        def fake_work(task, llm=None, **kw): seen.append(task["id"])
        with mock.patch.object(server.orchestrator, "work_task", side_effect=fake_work):
            started = server.resume_all_tenants()   # no llm: the resume must build its own router
            time.sleep(0.2)                      # the resume runs each task on its own thread
        self.assertIn(a, started)
        self.assertIn(b, started)
        self.assertIn(a, seen)
        self.assertIn(b, seen)


if __name__ == "__main__":
    unittest.main()
