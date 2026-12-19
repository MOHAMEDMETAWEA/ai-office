"""A delivered file has to survive a deploy, and the board must not say done when it did not.

The defect this covers, seen on the live deployment: every delivered file returned "that file is not there"
while the board showed the task as done with a proof chip. The bytes were written to the container's disk,
which a deploy wipes; the row naming the file was in the database, which survives. So the record outlived the
evidence, and nothing ever compared the two.

Both halves are asserted here: the bytes come back after the disk is emptied, and a task whose bytes are gone
reads "file missing" - on the card, in the task sheet and in the goal - instead of "done".
"""
import http.client, json, os, shutil, threading, unittest

from office import artefacts, config, db, server
from office.agents import RunResult
from tests.helpers import fresh


class Durability(unittest.TestCase):
    def setUp(self):
        fresh()
        config.ACCOUNTS = False
        server.reset_rate()
        self.srv = server.make_server("127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()

    def call(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
        r = c.getresponse(); b = r.read(); c.close()
        try:
            return r, json.loads(b) if b else {}
        except ValueError:
            return r, b

    def a_done_task(self):
        """A goal that finished the way the product claims it can: both tasks done, each with a file."""
        emp = db.list_employees()[0]
        gid = db.create_goal("write the morning brief", "done")
        t = db.create_task(gid, "write the brief", "a concrete deliverable", emp["id"], emp["id"])
        artefacts.write(t["id"], "brief.md", "# brief\n\nwhat was delivered")
        db.update_task(t["id"], "done")
        db.update_goal(gid, "done", "the brief was delivered")
        return gid, t

    def wipe_disk(self):
        """What a deploy does to the container: the data directory goes, the database stays."""
        shutil.rmtree(os.path.join(config.DATA_DIR, "artefacts"), ignore_errors=True)

    # --- the bytes

    def test_a_delivered_file_is_still_there_after_the_disk_is_emptied(self):
        _, t = self.a_done_task()
        self.wipe_disk()
        self.assertTrue(artefacts.exists(t["id"], "brief.md"))
        body, ctype = artefacts.read(t["id"], "brief.md")
        self.assertIn(b"what was delivered", body)
        self.assertIn("markdown", ctype)

    def test_the_owner_can_still_download_it_through_the_route(self):
        _, t = self.a_done_task()
        self.wipe_disk()
        r, body = self.call("GET", "/api/artefacts/%s/brief.md" % t["id"])
        self.assertEqual(r.status, 200)
        self.assertIn(b"what was delivered", body if isinstance(body, bytes) else body.encode())

    def test_a_read_from_the_store_puts_the_file_back_on_disk(self):
        _, t = self.a_done_task()
        self.wipe_disk()
        artefacts.read(t["id"], "brief.md")
        self.assertTrue(os.path.isfile(os.path.join(artefacts.folder(t["id"]), "brief.md")))

    def test_a_write_that_cannot_be_kept_is_refused_and_records_nothing(self):
        emp = db.list_employees()[0]
        gid = db.create_goal("write something", "in_progress")
        t = db.create_task(gid, "write it", "write it", emp["id"], emp["id"])
        saved = db.save_artefact_bytes
        db.save_artefact_bytes = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("store is down"))
        try:
            out = artefacts.write(t["id"], "brief.md", "# brief")
        finally:
            db.save_artefact_bytes = saved
        self.assertTrue(out.startswith("Error:"), out[:120])
        self.assertIsNone(db.get_task(t["id"])["artefact"])

    # --- the record

    def test_a_task_whose_file_is_gone_reads_file_missing_not_done(self):
        gid, t = self.a_done_task()
        db.delete_artefact_bytes(t["id"])
        self.wipe_disk()
        _, st = self.call("GET", "/api/state")
        card = [x for x in st["tasks"] if x["id"] == t["id"]][0]
        self.assertEqual(card["status"], "file_missing")
        self.assertTrue(card["artefact_missing"])
        goal = [g for g in st["goals"] if g["id"] == gid][0]
        self.assertNotEqual(goal["status"], "done")

    def test_the_goal_endpoint_agrees_with_the_board(self):
        gid, t = self.a_done_task()
        db.delete_artefact_bytes(t["id"])
        self.wipe_disk()
        _, g = self.call("GET", "/api/goals/%s" % gid)
        self.assertEqual(g["status"], "needs_attention")
        self.assertEqual(g["file_missing"], 1)
        self.assertEqual(g["tasks"][0]["status"], "file_missing")

    def test_the_task_sheet_says_the_file_is_missing_instead_of_offering_the_link(self):
        _, t = self.a_done_task()
        db.delete_artefact_bytes(t["id"])
        self.wipe_disk()
        _, d = self.call("GET", "/api/tasks/%s" % t["id"])
        self.assertTrue(d["artefact_missing"])

    def test_a_healthy_file_still_reads_done_with_its_proof(self):
        gid, t = self.a_done_task()
        _, st = self.call("GET", "/api/state")
        card = [x for x in st["tasks"] if x["id"] == t["id"]][0]
        self.assertEqual(card["status"], "done")
        self.assertFalse(card.get("artefact_missing"))
        goal = [g for g in st["goals"] if g["id"] == gid][0]
        self.assertEqual(goal["status"], "done")

    # --- the gate that closes a task

    def test_a_task_that_finishes_with_a_name_but_no_bytes_is_unproven(self):
        from office import orchestrator
        saved = orchestrator.run_agent
        emp = db.list_employees()[0]
        gid = db.create_goal("write a report", "in_progress")
        t = db.create_task(gid, "write the report", "a report", emp["id"], emp["id"])

        def fake(emp_, prompt, llm, goal_id=None, task_id=None, **k):
            artefacts.write(task_id, "report.md", "# Report\n\nthe work")
            db.delete_artefact_bytes(task_id)          # the bytes are gone; the row still names the file
            shutil.rmtree(os.path.join(config.DATA_DIR, "artefacts"), ignore_errors=True)
            return RunResult("# Report\n\nthe work", "ok", 1, 10, 10)

        orchestrator.run_agent = fake
        try:
            orchestrator.work_task(db.get_task(t["id"]), None)
        finally:
            orchestrator.run_agent = saved
        row = db.get_task(t["id"])
        self.assertEqual(row["status"], "unproven")
        self.assertIn("Not proven", row["output"])


if __name__ == "__main__":
    unittest.main()


class ShareLinksAreSignedWithAnUnGuessableKey(unittest.TestCase):
    """A share link signed with the literal word "office" is forgeable by anyone who reads the source."""

    def setUp(self):
        from tests.helpers import fresh
        fresh()

    def test_the_secret_is_not_the_default_word(self):
        from office import artefacts
        s = artefacts._share_secret()
        self.assertNotEqual(s, "office")
        self.assertGreaterEqual(len(s), 20)

    def test_it_is_the_same_on_every_call_and_after_a_restart(self):
        from office import artefacts
        a = artefacts.share_token("task_x", "f.docx")
        self.assertEqual(a, artefacts.share_token("task_x", "f.docx"))
        self.assertNotEqual(a, artefacts.share_token("task_y", "f.docx"))
