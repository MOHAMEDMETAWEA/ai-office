import http.client, json, threading, time, unittest
from office import config, db, events, server
from tests.helpers import fresh

class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from office import config as cfg
        cls._limits = (cfg.GOALS_PER_HOUR_ANON, cfg.GOALS_ANON_DAILY)
        cfg.GOALS_PER_HOUR_ANON, cfg.GOALS_ANON_DAILY = 1000, 1000   # these tests are not visitors
        fresh(); cls.srv = server.make_server("127.0.0.1", 0); cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        from office import config as cfg
        cfg.GOALS_PER_HOUR_ANON, cfg.GOALS_ANON_DAILY = cls._limits
        cls.srv.shutdown(); cls.srv.server_close()

    def call(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        data = raw if raw is not None else (json.dumps(body) if body is not None else None)
        c.request(method, path, data, {"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse(); b = r.read(); c.close()
        try: return r.status, json.loads(b)
        except ValueError: return r.status, b

    def wait(self, fn, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            v = fn()
            if v: return v
            time.sleep(0.1)
        self.fail("timeout")

    def test_01_index_and_state(self):
        s, b = self.call("GET", "/"); self.assertEqual(s, 200); self.assertIn(b"AI Office", b)
        s, st = self.call("GET", "/api/state"); self.assertEqual(s, 200)
        self.assertEqual(len(st["employees"]), 9); self.assertEqual(len(st["schedules"]), 2); self.assertEqual(st["approvals"], [])

    def test_02_goal_flow(self):
        s, r = self.call("POST", "/api/goals", {"text": "Launch a coffee brand"}); self.assertEqual(s, 202)
        g = self.wait(lambda: (lambda x: x if x["status"] == "done" else None)(self.call("GET", "/api/goals/" + r["goal_id"])[1]))
        self.assertEqual(len(g["tasks"]), 4)
        # A finished goal reads the sentence derived from its rows, never the last writer's prose: the derived one
        # cannot claim work that no row supports. The reviewer's report is still readable where it was written.
        self.assertIn("4 of 4 tasks finished", g["report"])
        self.assertIn("CEO report", g.get("review") or "", "the reviewer's own text is still readable, beside the sentence")
        self.assertGreater(g["usage"]["n"], 3)

    def test_02b_task_detail_export_and_rich_mock_output(self):
        s, r = self.call("POST", "/api/goals", {"text": "Launch a tea brand"}); gid = r["goal_id"]
        g = self.wait(lambda: (lambda x: x if x["status"] == "done" else None)(self.call("GET", "/api/goals/" + gid)[1]))
        by_role = {t["title"]: t for t in g["tasks"]}
        s, d = self.call("GET", "/api/tasks/" + by_role["Draft headline options"]["id"]); self.assertEqual(s, 200)
        self.assertEqual(d["owner_role"], "Copywriter"); self.assertIn("tea brand", d["output"]); self.assertIn("## Headline options", d["output"])
        self.assertIsNotNone(d["eval"]); self.assertGreaterEqual(d["usage"]["n"], 1)
        s, d = self.call("GET", "/api/tasks/" + by_role["Storyboard a 15s video"]["id"]); self.assertIn("| Shot |", d["output"])
        self.assertEqual(self.call("GET", "/api/tasks/nope")[0], 404)
        s, md = self.call("GET", f"/api/goals/{gid}/export"); self.assertEqual(s, 200)
        text = md.decode() if isinstance(md, bytes) else md
        self.assertIn("# Launch a tea brand", text); self.assertIn("## Research the market", text); self.assertIn("Report to the CEO", text)
        self.assertEqual(self.call("GET", "/api/goals/nope/export")[0], 404)
        st = self.call("GET", "/api/state")[1]; self.assertTrue(any(t.get("score") == 1.0 for t in st["tasks"]))

    def test_02c_morning_brief_goal_uses_assistant_and_health(self):
        s, r = self.call("POST", "/api/goals", {"text": "Prepare my morning brief"})
        g = self.wait(lambda: (lambda x: x if x["status"] in ("done", "needs_attention") else None)(self.call("GET", "/api/goals/" + r["goal_id"])[1]))
        owners = {db.get_employee(t["owner_id"])["role"] for t in g["tasks"]}; self.assertIn("Executive Assistant", owners)
        s, h = self.call("GET", "/api/health"); self.assertTrue(h["ok"]); self.assertEqual(h["employees"], 9)

    def test_03_hiring_via_http(self):
        n0 = len(db.list_employees()); _, r = self.call("POST", "/api/goals", {"text": "hire a social media manager"})
        a = self.wait(lambda: self.call("GET", "/api/state")[1]["approvals"])[0]; self.assertEqual(len(db.list_employees()), n0)
        s, res = self.call("POST", f"/api/approvals/{a['id']}/approve", {}); self.assertEqual((s, res["status"]), (200, "approved"))
        self.assertEqual(len(db.list_employees()), n0 + 1)
        self.assertEqual(self.call("POST", f"/api/approvals/{a['id']}/approve", {})[0], 409)       # no re-approval
        self.assertEqual(self.call("POST", "/api/approvals/nope/reject", {})[0], 409)

    def test_04_chat_and_history(self):
        eid = db.employee_by_role("Copywriter")["id"]
        s, r = self.call("POST", "/api/chat", {"employee_id": eid, "text": "hello Sara"}); self.assertEqual(s, 200); self.assertIn("Copywriter", r["reply"])
        s, h = self.call("GET", "/api/chat?employee_id=" + eid); self.assertEqual([m["role"] for m in h], ["user", "assistant"])
        gm = db.employee_by_role("General Manager")["id"]; s, r = self.call("POST", "/api/chat", {"employee_id": gm, "text": "hi"}); self.assertEqual(s, 200)

    def test_05_meeting(self):
        ids = [db.employee_by_role(x)["id"] for x in ("Copywriter", "Ads Reviewer")]
        s, r = self.call("POST", "/api/meetings", {"topic": "Q1 plan", "participants": ids}); self.assertEqual(s, 202)
        m = self.wait(lambda: (lambda x: x if x["status"] == "done" else None)(self.call("GET", "/api/meetings/" + r["meeting_id"])[1]), 20)
        self.assertEqual(len(m["transcript"]), 6)

    def test_06_validation_and_errors(self):
        self.assertEqual(self.call("POST", "/api/goals", {})[0], 400); self.assertEqual(self.call("POST", "/api/goals", raw="{bad")[0], 400)
        self.assertEqual(self.call("POST", "/api/goals", raw="[1]")[0], 400); self.assertEqual(self.call("POST", "/api/goals", {"text": "x" * 70000})[0], 413)
        self.assertEqual(self.call("POST", "/api/chat", {"employee_id": "zzz", "text": "x"})[0], 404)
        self.assertEqual(self.call("POST", "/api/meetings", {"topic": "t", "participants": ["zzz"]})[0], 404)
        self.assertEqual(self.call("POST", "/api/meetings", {"topic": "t", "participants": "x"})[0], 400)
        self.assertEqual(self.call("GET", "/api/nope")[0], 404); self.assertEqual(self.call("GET", "/etc/passwd")[0], 404)
        self.assertEqual(self.call("GET", "/api/goals/zzz")[0], 404)

    def test_07_schedules(self):
        sid = db.list_schedules()[0]["id"]; s, r = self.call("POST", f"/api/schedules/{sid}/toggle", {}); self.assertTrue(r["enabled"])
        self.call("POST", f"/api/schedules/{sid}/toggle", {}); self.assertFalse(db.list_schedules()[0]["enabled"])
        self.assertEqual(self.call("POST", f"/api/schedules/{sid}/run", {})[0], 202)
        self.wait(lambda: any(t["title"] == "Daily AI digest" and t["status"] == "done" for t in db.list_tasks()))

    def test_08_sse_stream_and_replay(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10); c.request("GET", "/api/events"); r = c.getresponse()
        self.assertEqual(r.getheader("Content-Type"), "text/event-stream")
        got, replay_done = [], threading.Event()
        def reader():
            for line in r:
                if line.startswith(b"data: "):
                    ev = json.loads(line[6:]); got.append(ev)
                    if ev.get("type") == "replay_done": replay_done.set()
        threading.Thread(target=reader, daemon=True).start()
        # The stream opens with up to fifty buffered events and closes the replay with replay_done. Waiting for a
        # "report" instead of for replay_done returned in the middle of a replay that already held an older report,
        # and the assertion below then ran before the replay's own goal_created had been read: the test failed under
        # load and passed alone.
        self.assertTrue(replay_done.wait(5), "the stream never finished its replay")
        mark = len(got)
        self.call("POST", "/api/goals", {"text": "sse check goal"})
        self.wait(lambda: any(e["type"] == "report" for e in got[mark:])); c.close()
        self.assertTrue({"goal_created", "task_created", "agent_state"} <= {e["type"] for e in got})

    def test_09_metrics(self):
        s, m = self.call("GET", "/api/metrics"); self.assertEqual(s, 200); self.assertGreater(m["total_cost_usd"], 0)

    def test_99_catalog_api(self):
        s, c = self.call("GET", "/api/catalog"); self.assertEqual(s, 200); self.assertEqual(len(c), 10)
        n0 = len(db.list_employees()); s, a = self.call("POST", "/api/catalog/hire", {"key": "legal"}); self.assertEqual(s, 202)
        self.assertEqual(len(db.list_employees()), n0)
        self.assertEqual(self.call("POST", "/api/catalog/hire", {"key": "legal"})[0], 409)
        self.assertEqual(self.call("POST", "/api/catalog/hire", {"key": "nope"})[0], 404)
        self.assertEqual(self.call("POST", "/api/catalog/hire", {})[0], 400)
        self.assertEqual(self.call("POST", "/api/approvals/%s/approve" % a["id"])[0], 200)
        self.assertEqual(len(db.list_employees()), n0 + 1)


class Auth(unittest.TestCase):
    def test_token_required(self):
        fresh(); config.TOKEN = "s3cret-token"; srv = server.make_server("127.0.0.1", 0); threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def get(path, h=None):
                c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1]); c.request("GET", path, headers=h or {}); r = c.getresponse(); r.read(); return r.status
            self.assertEqual(get("/api/state"), 401); self.assertEqual(get("/api/state", {"Authorization": "Bearer wrong"}), 401)
            self.assertEqual(get("/api/state", {"Authorization": "Bearer s3cret-token"}), 200)
            self.assertEqual(get("/api/state", {"X-Office-Token": "s3cret-token"}), 200)
            self.assertEqual(get("/api/state", {"Cookie": "office_token=s3cret-token"}), 200)
            self.assertEqual(get("/api/state?token=s3cret-token"), 401)        # a token in the URL is no longer accepted
            self.assertEqual(get("/"), 200)                                   # static page is public; API is not
        finally: config.TOKEN = ""; srv.shutdown(); srv.server_close()

if __name__ == "__main__": unittest.main()

class Fairness(unittest.TestCase):
    """One account may not hold every slot, and a goal that waits is told where it is.

    Before this the only limit was one global BoundedSemaphore: a customer who started three goals took every slot
    the deployment had, every other customer waited behind them, and the page said only "queued", which is a status
    with nothing in it. The fix is the account's own share plus a position, not a scheduler.
    """

    def setUp(self):
        self._saved = (config.MAX_PARALLEL_GOALS, config.MAX_GOALS_PER_ACCOUNT)
        config.MAX_PARALLEL_GOALS, config.MAX_GOALS_PER_ACCOUNT = 2, 1
        server._sem = threading.BoundedSemaphore(2)
        self._clear()
        self.addCleanup(self._restore)

    def _clear(self):
        with server._QUEUE_LOCK:
            server._waiting.clear()
        server._account_sems.clear(); server._slots.clear()

    def _restore(self):
        config.MAX_PARALLEL_GOALS, config.MAX_GOALS_PER_ACCOUNT = self._saved
        server._sem = threading.BoundedSemaphore(config.MAX_PARALLEL_GOALS)
        self._clear()

    def _until(self, fn, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            if fn(): return True
            time.sleep(0.02)
        return False

    def test_one_account_cannot_hold_every_slot(self):
        from office import tenancy
        started, release = [], threading.Event()

        def job(tag):
            started.append(tag)
            release.wait(10)

        with tenancy.scoped("co_a", None):
            server.spawn(job, "a1", key="g1")
            server.spawn(job, "a2", key="g2")
        self.assertTrue(self._until(lambda: started), "the first goal never started")
        time.sleep(0.4)
        self.assertEqual(started, ["a1"], "one account's second goal started while its first was still running")
        self.assertEqual(server._positions("co_a"), {"g2": 1}, "the waiting goal did not know it was first in line")
        with tenancy.scoped("co_b", None):
            server.spawn(job, "b1", key="g3")
        self.assertTrue(self._until(lambda: "b1" in started), "another account was starved by the first account's queue")
        release.set()
        self.assertTrue(self._until(lambda: "a2" in started), "the queued goal never started once the slot came free")

class Interrupted(unittest.TestCase):
    """A restart mid-goal must not leave work that claims to be running.

    On 14 Dec a restart during a goal left a task in_progress with no runner, the goal in_progress with no report,
    and POST /api/tasks/<id>/retry answering 409 "task is already running": the customer was told their work was
    running and then told it could not be run again. Nothing can be running in a process that has just booted.
    """

    def setUp(self):
        fresh()
        from office import server as srv_mod
        with srv_mod._QUEUE_LOCK:
            srv_mod._reconciled.clear()
        self.addCleanup(lambda: srv_mod._reconciled.clear())

    def test_work_a_dead_process_left_running_is_failed_and_can_be_retried(self):
        from office import server as srv_mod, tenancy
        gid = db.create_goal("اكتب رسالة ترحيب قصيرة")
        emp = db.list_employees()[0]
        t1 = db.create_task(gid, "first", "do the first thing", emp["id"], emp["id"])
        t2 = db.create_task(gid, "second", "do the second thing", emp["id"], emp["id"])
        db.update_task(t1["id"], "done", "finished before the restart")
        db.update_task(t2["id"], "in_progress")
        db.update_goal(gid, "in_progress")

        with tenancy.scoped(None, None):
            srv_mod.reconcile_stale_work()

        t2_after = db.get_task(t2["id"])
        g_after = db.get_goal(gid)
        self.assertEqual(t2_after["status"], "failed", "a task left in_progress by a dead process is still running")
        self.assertEqual(db.get_task(t1["id"])["status"], "done", "work that finished before the restart was undone")
        self.assertEqual(db.get_task(t1["id"])["output"], "finished before the restart")
        self.assertEqual(g_after["status"], "failed", "the goal still claims to be running with nothing running")
        self.assertIn("restarted", (g_after.get("report") or ""), "the goal must say what happened, not fail silently")
        self.assertNotIn(t2["id"], srv_mod._slots)

    def test_a_goal_with_work_still_to_do_keeps_its_backlog(self):
        from office import server as srv_mod, tenancy
        gid = db.create_goal("خطة تسويق قصيرة")
        emp = db.list_employees()[0]
        db.create_task(gid, "queued", "not started", emp["id"], emp["id"])
        db.update_goal(gid, "in_progress")
        with tenancy.scoped(None, None):
            srv_mod.reconcile_stale_work()
        self.assertEqual(db.get_goal(gid)["status"], "in_progress",
                         "a goal with a task still in the backlog has work left and must not be failed")
