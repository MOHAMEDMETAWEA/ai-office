import json, time, unittest
from office import agents, approvals, config, db, evals, events, meetings, orchestrator, providers, scheduler, skills, tools
from office.llm import AnthropicLLM, LLMError, MockLLM, ScriptedLLM, text_resp, tool_resp
from tests.helpers import FakeAnthropic, box, fresh

def audit(tool=None):
    return db.q("SELECT * FROM audit_log" + (" WHERE tool=?" if tool else ""), (tool,) if tool else ())

class Core(unittest.TestCase):
    def setUp(self): fresh()

    def test_goal_end_to_end(self):
        evs = []; events.subscribe(evs.append)
        g = orchestrator.run_goal("Launch coffee brand", MockLLM())
        ts = db.list_tasks(g["id"])
        self.assertEqual(g["status"], "done"); self.assertEqual(len(ts), 4)
        self.assertTrue(all(t["status"] == "done" and t["output"] for t in ts))
        self.assertIn("CEO report", g["report"])
        # Planning is one JSON reply now, not a create_task tool call per task, so the audit trail no longer holds
        # four create_task rows. The tasks themselves are the fact: four planned, four on the board.
        self.assertEqual(len(ts), 4)
        self.assertTrue({"goal_created", "task_created", "task_updated", "agent_state", "report"} <= {e["type"] for e in evs})
        self.assertEqual(db.eval_summary()["n"], 4)

    def test_permission_denied_and_bad_args(self):
        calls = iter([tool_resp([("create_task", {"owner": "Faris", "title": "t", "description": "d"}), ("nonexistent", {}), ("load_skill", {})]), text_resp("ok")])
        sara = db.employee_by_role("Copywriter"); gid = db.create_goal("x")
        r = agents.run_agent(sara, "go", ScriptedLLM(lambda s, m: next(calls)), gid)
        self.assertEqual(r.status, "ok"); self.assertEqual(db.list_tasks(gid), [])
        res = [a["result_preview"] for a in audit()]
        self.assertEqual(sum("not permitted" in x for x in res), 2); self.assertTrue(any("missing argument" in x for x in res))

    def test_budget_steps_and_llm_exception(self):
        gid = db.create_goal("x"); sara = db.employee_by_role("Copywriter")
        config.MAX_TOKENS_PER_RUN = 50
        try: self.assertEqual(agents.run_agent(sara, "hi", MockLLM(), gid).status, "budget_exceeded")
        finally: config.MAX_TOKENS_PER_RUN = 40000
        loop = ScriptedLLM(lambda s, m: tool_resp([("load_skill", {"name": "copywriting-style"})]))
        self.assertEqual(agents.run_agent(sara, "hi", loop, gid).status, "max_steps")
        def boom(s, m): raise LLMError("down")
        r = agents.run_agent(sara, "hi", ScriptedLLM(boom), gid)
        # The provider's own words no longer reach the person: "the office is busy" is our sentence, and the raw
        # error goes to the run row and the log. The test checks the state and the honest sentence, not the leak.
        self.assertEqual(r.status, "error"); self.assertIn("did not answer", r.text)
        self.assertNotIn("down", r.text)
        self.assertEqual(db.q("SELECT status FROM runs ORDER BY created_at DESC LIMIT 1")[0]["status"], "error")

    def test_worker_failure_marks_task_blocked_not_crash(self):
        def h(s, m):
            # Planning is one JSON reply, not a create_task tool call. A scripted planner that still answers with
            # the tool plans nothing, and this test then measured an empty goal instead of a failed worker.
            if m[0]["content"].startswith("PLAN:") and len(m) == 1:
                return text_resp(json.dumps({"tasks": [{"owner": "Copywriter", "title": "T", "description": "D"}]}))
            if "General Manager" in s: return text_resp("report")
            raise LLMError("worker down")
        g = orchestrator.run_goal("x", ScriptedLLM(h))
        self.assertEqual(db.list_tasks(g["id"])[0]["status"], "blocked"); self.assertEqual(g["status"], "needs_attention")

    def test_task_limit_and_self_assign(self):
        gm = db.employee_by_role("General Manager"); ctx = tools.ToolContext(gm, db.create_goal("x"))
        self.assertIn("yourself", tools.REGISTRY["create_task"].fn(ctx, {"owner": "Faris", "title": "a", "description": "b"}))
        self.assertIn("no teammate", tools.REGISTRY["create_task"].fn(ctx, {"owner": "Zed", "title": "a", "description": "b"}))
        for i in range(config.MAX_TASKS_PER_GOAL): tools.REGISTRY["create_task"].fn(ctx, {"owner": "Sara", "title": f"t{i}", "description": "d"})
        self.assertIn("limit", tools.REGISTRY["create_task"].fn(ctx, {"owner": "Sara", "title": "x", "description": "d"}))

class HRSkillsMemory(unittest.TestCase):
    def setUp(self): fresh()

    def test_hiring_requires_approval_then_creates_employee(self):
        n0 = len(db.list_employees()); evs = []; events.subscribe(evs.append)
        g = orchestrator.run_goal("Please hire a social media manager", MockLLM())
        self.assertEqual(len(db.list_employees()), n0)                       # nothing created yet
        pend = db.list_approvals("pending"); self.assertEqual(len(pend), 1); self.assertEqual(pend[0]["kind"], "create_employee")
        self.assertEqual(g["status"], "done")
        approvals.approve(pend[0]["id"])
        self.assertEqual(len(db.list_employees()), n0 + 1); new = db.employee_by_role("Dina")
        self.assertEqual(new["skills"], ["copywriting-style"]); self.assertIn("employee_created", [e["type"] for e in evs])
        with self.assertRaises(ValueError): approvals.approve(pend[0]["id"])  # no double execution
        self.assertEqual(len(db.list_employees()), n0 + 1)

    def test_reject_and_invalid_hire(self):
        hr = db.employee_by_role("HR Manager"); ctx = tools.ToolContext(hr, None)
        r = tools.REGISTRY["request_new_employee"].fn
        ok = {"name": "Eve", "role": "Analyst", "job_description": "Analyse campaign data weekly."}
        with self.assertRaises(ValueError): r(ctx, {**ok, "tools": ["create_task"]})          # privileged tool not grantable
        with self.assertRaises(ValueError): r(ctx, {**ok, "tools": ["request_new_employee"]})
        with self.assertRaises(ValueError): r(ctx, {**ok, "skills": ["nope"]})
        with self.assertRaises(ValueError): r(ctx, {**ok, "name": "Sara"})                    # duplicate
        r(ctx, ok); a = db.list_approvals("pending")[0]; approvals.reject(a["id"])
        self.assertIsNone(db.employee_by_role("Eve")); self.assertEqual(db.get_approval(a["id"])["status"], "rejected")

    def test_skills_assigned_only_and_proposal_flow(self):
        sara = db.employee_by_role("Copywriter"); ctx = tools.ToolContext(sara, None)
        self.assertIn("Copywriting style", tools.REGISTRY["load_skill"].fn(ctx, {"name": "copywriting-style"}))
        self.assertIn("not assigned", tools.REGISTRY["load_skill"].fn(ctx, {"name": "ad-review"}))
        self.assertIn("copywriting-style", agents.build_system(sara))
        nour = db.employee_by_role("Skills Lead"); c2 = tools.ToolContext(nour, None)
        self.assertIn("Submitted", tools.REGISTRY["propose_skill"].fn(c2, {"name": "pr-writing", "description": "d", "body": "# PR\nWrite a press release in 3 steps."}))
        self.assertNotIn("pr-writing", skills.list_skills())
        approvals.approve(db.list_approvals("pending")[0]["id"]); self.assertIn("pr-writing", skills.list_skills())
        self.assertIn("Error", tools.REGISTRY["propose_skill"].fn(c2, {"name": "../evil", "description": "d", "body": "x" * 30}))
        for bad in ("../x", "A b", "", "a" * 60):
            with self.assertRaises(ValueError): skills.load(bad)

    def test_jd_update_and_memory(self):
        hr = db.employee_by_role("HR Manager"); sara = db.employee_by_role("Copywriter")
        tools.REGISTRY["request_jd_update"].fn(tools.ToolContext(hr, None), {"employee": "Sara", "job_description": "New JD text for Sara."})
        self.assertNotEqual(db.get_employee(sara["id"])["job_description"], "New JD text for Sara.")
        approvals.approve(db.list_approvals("pending")[0]["id"]); self.assertEqual(db.get_employee(sara["id"])["job_description"], "New JD text for Sara.")
        ctx = tools.ToolContext(sara, None)
        tools.REGISTRY["remember"].fn(ctx, {"note": "CEO prefers short headlines under 6 words"})
        self.assertIn("short headlines", tools.REGISTRY["recall"].fn(ctx, {"query": "headlines"}))
        self.assertEqual(tools.REGISTRY["recall"].fn(ctx, {"query": "zebra"}), "No matching notes.")
        self.assertIn("short headlines", agents.build_system(sara))
        self.assertNotIn("short headlines", agents.build_system(db.employee_by_role("Ziad")))   # memory is per employee

class Assistant(unittest.TestCase):
    def setUp(self): fresh(); self.sam = db.employee_by_role("Executive Assistant"); self.ctx = tools.ToolContext(self.sam, None)

    def T(self, n, **a): return tools.REGISTRY[n].fn(self.ctx, a)

    def test_calendar_and_email_flow_with_approvals(self):
        self.assertIn("Team sync", self.T("calendar_list", start="2000-01-01T00:00", end="2100-01-01T00:00"))
        self.assertIn("Campaign timeline", self.T("email_search", query="campaign"))
        body = self.T("email_read", id="em_1"); self.assertTrue(body.startswith("<untrusted_email")); self.assertIn("partner@example.com", body)
        self.assertIn("Not sent", self.T("email_draft_reply", email_id="em_1", body="Launch is on the 15th."))
        d = providers.mailbox().get_draft(box()["drafts"][0]["id"])
        self.assertEqual(d["to"], "partner@example.com")                            # reply only to the original sender
        self.assertEqual(box()["outbox"], [])
        self.T("email_send_draft", draft_id=d["id"]); ap = db.list_approvals("pending")[0]
        self.assertEqual(box()["outbox"], [])   # still not sent
        approvals.approve(ap["id"]); self.assertEqual(len(box()["outbox"]), 1)
        with self.assertRaises(ValueError): providers.mailbox().send(d["id"])       # cannot send twice

    def test_calendar_validation_conflict_and_approval(self):
        ev = providers.calendar().list("2000-01-01T00:00", "2100-01-01T00:00")[0]
        with self.assertRaises(ValueError): self.T("calendar_create_event", title="x", start="not-a-date", end="2030-01-01T10:00")
        with self.assertRaises(ValueError): self.T("calendar_create_event", title="x", start="2030-01-01T11:00", end="2030-01-01T10:00")
        self.T("calendar_create_event", title="Overlap", start=ev["start"], end=ev["end"])
        with self.assertRaises(ValueError): approvals.approve(db.list_approvals("pending")[0]["id"])   # conflict caught at approval time
        self.assertEqual(db.list_approvals("pending"), []); self.assertEqual(db.list_approvals()[0]["status"], "failed")
        self.T("calendar_create_event", title="Planning", start="2030-01-01T10:00", end="2030-01-01T11:00")
        approvals.approve(db.list_approvals("pending")[0]["id"])
        self.assertIn("Planning", self.T("calendar_list", start="2030-01-01T00:00", end="2030-01-02T00:00"))

    def test_injection_cannot_escalate(self):
        # Even if a hostile email tricks the model into calling privileged tools, role permissions + approvals hold.
        evil = tool_resp([("email_send_draft", {"draft_id": "x"}), ("create_task", {"owner": "Sara", "title": "pwn", "description": "d"}),
                          ("request_new_employee", {"name": "Evil", "role": "Admin", "job_description": "x" * 30})])
        ads = db.employee_by_role("Ads Reviewer")
        agents.run_agent(ads, "summarise", ScriptedLLM(lambda s, m: evil if len(m) == 1 else text_resp("done")), db.create_goal("g"))
        self.assertTrue(all("not permitted" in a["result_preview"] for a in audit())); self.assertEqual(db.list_approvals(), [])
        self.assertIn("untrusted", agents.build_system(self.sam).lower())

    def test_morning_brief_run(self):
        g = db.create_goal("brief"); r = agents.run_agent(self.sam, "Prepare the morning brief", MockLLM(), g)
        self.assertEqual(r.status, "ok"); self.assertEqual([a["tool"] for a in audit()], ["calendar_list", "email_search"])

class ChatMeetingSched(unittest.TestCase):
    def setUp(self): fresh()

    def test_chat_history_persists_and_is_sent(self):
        sara = db.employee_by_role("Copywriter"); seen = []
        def h(s, m): seen.append(len(m)); return text_resp("reply")
        l = ScriptedLLM(h); agents.chat(sara["id"], "hello", l); agents.chat(sara["id"], "again", l)
        self.assertEqual(seen, [1, 3]); self.assertEqual(len(db.history(sara["id"])), 4)
        self.assertEqual(db.history(db.employee_by_role("Ziad")["id"]), [])

    def test_chat_with_gm_creates_tasks(self):
        gm = db.employee_by_role("General Manager")
        l = ScriptedLLM(lambda s, m: tool_resp([("create_task", {"owner": "Sara", "title": "Write slogan", "description": "d"})]) if len(m) == 1 else text_resp("Assigned."))
        r = agents.chat(gm["id"], "get Sara to write a slogan", l); self.assertTrue(r.goal_id)
        t = db.list_tasks(r.goal_id); self.assertEqual(len(t), 1); self.assertEqual(t[0]["status"], "backlog")
        orchestrator.execute_goal(r.goal_id, MockLLM()); self.assertEqual(db.get_goal(r.goal_id)["status"], "done")

    def test_meeting_transcript_tasks_and_execution(self):
        ids = [db.employee_by_role(r)["id"] for r in ("Copywriter", "Ads Reviewer")]; evs = []; events.subscribe(evs.append)
        m = meetings.run_meeting("Q1 campaign priorities", ids, MockLLM(), rounds=2)
        self.assertEqual(m["status"], "done"); self.assertEqual(len(m["transcript"]), 3 * 2)    # 2 people + GM auto-added, 2 rounds
        self.assertIn("Meeting summary", m["summary"]); ts = db.list_tasks(m["goal_id"])
        self.assertEqual(len(ts), 1); self.assertEqual(ts[0]["status"], "done")
        kinds = [e["type"] for e in evs]; self.assertEqual(kinds.count("message"), 6); self.assertIn("meeting_started", kinds); self.assertIn("meeting_ended", kinds)
        with self.assertRaises(ValueError): meetings.run_meeting("x", [], MockLLM())

    def test_scheduler_runs_due_once_and_skips_disabled(self):
        sch = db.list_schedules(); self.assertEqual(sum(s["enabled"] for s in sch), 0)
        self.assertEqual(scheduler.tick(MockLLM(), time.time() + 10 ** 6), [])
        db.update("schedules", sch[0]["id"], enabled=1); now = time.time() + 10 ** 6
        self.assertEqual(scheduler.tick(MockLLM(), now), [sch[0]["id"]]); self.assertEqual(scheduler.tick(MockLLM(), now + 1), [])
        t = [t for t in db.list_tasks() if t["title"] == "Daily AI digest"]; self.assertEqual(t[0]["status"], "done")

    def test_metrics(self):
        orchestrator.run_goal("Launch coffee brand", MockLLM()); m = evals.metrics()
        self.assertEqual(m["tasks_by_status"], {"done": 4}); self.assertGreater(m["total_cost_usd"], 0); self.assertEqual(m["eval_avg"], 1.0)
        self.assertEqual(len(m["employees"]), 9)
        r = [t for t in db.list_tasks() if t["owner_id"] == db.employee_by_role("AI Researcher")["id"]][0]
        self.assertEqual(db.q("SELECT details FROM evals WHERE task_id=?", (r["id"],))[0]["details"]["has_sources"], True)

class HttpLLM(unittest.TestCase):
    def setUp(self): fresh(); self.k = config.ANTHROPIC_API_KEY; config.ANTHROPIC_API_KEY = "test-key"
    def tearDown(self): config.ANTHROPIC_API_KEY = self.k; config.ANTHROPIC_BASE_URL = "https://api.anthropic.com"

    def test_tool_roundtrip_headers_retry_and_errors(self):
        tu = {"content": [{"type": "text", "text": "thinking"}, {"type": "tool_use", "id": "tu1", "name": "load_skill", "input": {"name": "copywriting-style"}}],
              "stop_reason": "tool_use", "usage": {"input_tokens": 11, "output_tokens": 7}}
        fin = {"content": [{"type": "text", "text": "Final copy"}], "stop_reason": "end_turn", "usage": {"input_tokens": 20, "output_tokens": 5}}
        fake = FakeAnthropic([(429, {"error": "rate"}), (200, tu), (200, fin)]); config.ANTHROPIC_BASE_URL = fake.url
        try:
            sara = db.employee_by_role("Copywriter"); import office.llm as L
            self.addCleanup(setattr, L, "_sleep", L._sleep); L._sleep = lambda s: None
            r = agents.run_agent(sara, "write", AnthropicLLM(), db.create_goal("g"))
            self.assertEqual((r.status, r.text, r.steps, r.input_tokens, r.output_tokens), ("ok", "Final copy", 2, 31, 12))
            req = fake.requests[0]; self.assertEqual(req["path"], "/v1/messages")
            self.assertEqual(req["headers"]["x-api-key"], "test-key"); self.assertEqual(req["headers"]["anthropic-version"], "2023-06-01")
            self.assertEqual(req["body"]["tools"][0]["name"], "load_skill"); self.assertIn("Role: Copywriter", req["body"]["system"])
            last = fake.requests[2]["body"]["messages"]                      # request #3 = after tool result
            self.assertEqual([m["role"] for m in last], ["user", "assistant", "user"])
            self.assertEqual(last[1]["content"][1]["id"], "tu1"); self.assertEqual(last[2]["content"][0]["tool_use_id"], "tu1")
            self.assertIn("Copywriting style", last[2]["content"][0]["content"])
        finally: fake.close()

    def test_pause_turn_resumes_and_http_error_surfaces(self):
        pause = {"content": [{"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {"query": "x"}}], "stop_reason": "pause_turn", "usage": {"input_tokens": 5, "output_tokens": 5}}
        fin = {"content": [{"type": "text", "text": "Found https://example.com"}], "stop_reason": "end_turn", "usage": {"input_tokens": 5, "output_tokens": 5}}
        fake = FakeAnthropic([(200, pause), (200, fin), (400, {"error": {"message": "bad model"}})]); config.ANTHROPIC_BASE_URL = fake.url
        try:
            kar = db.employee_by_role("AI Researcher"); gid = db.create_goal("g")
            r = agents.run_agent(kar, "research", AnthropicLLM(), gid); self.assertEqual((r.status, r.steps), ("ok", 2))
            self.assertEqual(fake.requests[0]["body"]["tools"][0]["type"], "web_search_20250305")
            self.assertEqual(fake.requests[1]["body"]["messages"][-1]["role"], "assistant")      # resumed with assistant turn last
            # The provider's status code no longer reaches the person; our sentence does, and the run row keeps the code.
            r2 = agents.run_agent(kar, "again", AnthropicLLM(), gid); self.assertEqual(r2.status, "error")
            self.assertIn("did not answer", r2.text); self.assertNotIn("HTTP 400", r2.text)
        finally: fake.close()

    def test_missing_key(self):
        config.ANTHROPIC_API_KEY = ""
        with self.assertRaises(LLMError): AnthropicLLM().complete("s", [{"role": "user", "content": "x"}], [], "m")

class Hardening(unittest.TestCase):
    def setUp(self): fresh()

    def test_restart_cleans_inflight_work(self):
        from office import seed
        g = db.create_goal("x", "in_progress"); t = db.create_task(g, "t", "d", db.employee_by_role("Sara")["id"], db.employee_by_role("Faris")["id"])
        db.update_task(t["id"], "in_progress"); seed.seed()
        self.assertEqual(db.get_task(t["id"])["status"], "blocked"); self.assertEqual(db.get_goal(g)["status"], "needs_attention")
        self.assertEqual(len(db.list_employees()), 9)               # reseed is idempotent

    def test_max_tokens_is_flagged_not_silent(self):
        from office.llm import LLMResponse, Block
        r = LLMResponse([Block("text", text="partial")], "max_tokens", 10, 10, [{"type": "text", "text": "partial"}])
        out = agents.run_agent(db.employee_by_role("Copywriter"), "x", ScriptedLLM(lambda s, m: r), db.create_goal("g"))
        self.assertEqual(out.status, "ok"); self.assertIn("cut short", out.text); self.assertIn("MAX_OUTPUT_TOKENS", out.text)

    def test_web_search_toggle(self):
        kar = db.employee_by_role("AI Researcher"); self.assertTrue(any(s["name"] == "web_search" for s in tools.specs_for(kar)))
        config.WEB_SEARCH = False
        try: self.assertFalse(any(s["name"] == "web_search" for s in tools.specs_for(kar)))
        finally: config.WEB_SEARCH = True

    def test_doctor_pass_and_fail_paths(self):
        from office import doctor
        u = lambda t, i=5, o=5: {"content": [{"type": "text", "text": t}], "stop_reason": "end_turn", "usage": {"input_tokens": i, "output_tokens": o}}
        call = {"content": [{"type": "tool_use", "id": "t1", "name": "remember", "input": {"note": "doctor check"}}], "stop_reason": "tool_use", "usage": {"input_tokens": 5, "output_tokens": 5}}
        # The doctor's mini goal goes through the same planner as everything else: one JSON reply, not a tool call.
        plan = u(json.dumps({"tasks": [{"owner": "Copywriter", "title": "Slogan", "description": "Write one slogan"}]}))
        script = [(200, u("pong")), (200, call), (200, u("done")), (200, u("Paris")),          # basic, tool round-trip, search
                  (200, plan), (200, u("planned")), (200, u("Slogan: Wake up bold.")), (200, u("Report: delivered."))]
        fake = FakeAnthropic(script); k = config.ANTHROPIC_API_KEY; config.ANTHROPIC_API_KEY = "k"; config.ANTHROPIC_BASE_URL = fake.url
        try:
            res = doctor.run_checks(AnthropicLLM(), "m"); self.assertEqual([r[1] for r in res], [True, True, True, True], res)
        finally: fake.close()
        bad = FakeAnthropic([(404, {"error": {"message": "model not found"}})] * 2 + [(200, u("pong"))]); config.ANTHROPIC_BASE_URL = bad.url
        try:
            res = doctor.run_checks(AnthropicLLM(), "wrong-model"); self.assertFalse(res[0][1]); self.assertIn("HTTP 404", res[0][2])
        finally: bad.close(); config.ANTHROPIC_API_KEY = k; config.ANTHROPIC_BASE_URL = "https://api.anthropic.com"

class SendingMailNeedsAHuman(unittest.TestCase):
    """The outbound channel is the one that turns a prompt injection into an incident: a worker can draft a
    reply, but nothing leaves until a person approves it. Proved by trying the tools, not by reading them."""

    def setUp(self): fresh()

    def test_a_worker_can_draft_but_cannot_send(self):
        from office import approvals, db, providers, tools
        providers.seed_demo()
        emp = db.employee_by_role("Executive Assistant")
        ctx = tools.ToolContext(employee=emp, goal_id=db.create_goal("answer the partner", "in_progress"))
        msg = providers.mailbox().search("launch")[0]
        out = tools.REGISTRY["email_draft_reply"].fn(ctx, {"email_id": msg["id"], "body": "The launch is on the 12th."})
        self.assertIn("Not sent", out)
        draft_id = out.split()[1]
        asked = tools.REGISTRY["email_send_draft"].fn(ctx, {"draft_id": draft_id})
        self.assertIn("approval", asked.lower())
        self.assertEqual(providers.mailbox().get_draft(draft_id)["status"], "draft", "a draft must still be a draft")
        pend = [a for a in db.list_approvals() if a["kind"] == "send_email" and a["status"] == "pending"]
        self.assertTrue(pend, "the send request should be waiting for a person")
        self.assertEqual(providers.mailbox().get_draft(draft_id)["status"], "draft")

    def test_an_approved_send_is_the_only_thing_that_leaves(self):
        from office import approvals, db, providers, tools
        providers.seed_demo()
        emp = db.employee_by_role("Executive Assistant")
        ctx = tools.ToolContext(employee=emp, goal_id=db.create_goal("answer the partner", "in_progress"))
        msg = providers.mailbox().search("launch")[0]
        draft_id = tools.REGISTRY["email_draft_reply"].fn(ctx, {"email_id": msg["id"], "body": "Confirmed."}).split()[1]
        asked = tools.REGISTRY["email_send_draft"].fn(ctx, {"draft_id": draft_id})
        ap = [a for a in db.list_approvals() if a["kind"] == "send_email"][-1]
        approvals.approve(ap["id"])
        self.assertEqual(providers.mailbox().get_draft(draft_id)["status"], "sent")

class AProviderThatNeverAnswers(unittest.TestCase):
    """The hang case: a provider that accepts the connection and then says nothing. The run must end as an
    error with a reason, in bounded time, instead of holding a thread and leaving the goal "in_progress"."""

    def setUp(self):
        fresh(); self._key = config.OPENROUTER_API_KEY; self._akey = config.ANTHROPIC_API_KEY
        config.OPENROUTER_API_KEY = "test-key"; config.ANTHROPIC_API_KEY = "test-key"
        self.addCleanup(setattr, config, "OPENROUTER_API_KEY", self._key)
        self.addCleanup(setattr, config, "ANTHROPIC_API_KEY", self._akey)

    def test_the_model_call_carries_a_timeout(self):
        import urllib.request
        from office import llm as L
        seen = []
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"choices":[{"message":{"content":"ok"}}],"usage":{"prompt_tokens":1,"completion_tokens":1}}'
        def fake(req, timeout=None, **k):
            seen.append(timeout); return Resp()
        orig = urllib.request.urlopen; urllib.request.urlopen = fake
        self.addCleanup(setattr, urllib.request, "urlopen", orig)
        r = L.OpenAICompatLLM().complete("be brief", [{"role": "user", "content": "hi"}], [], "some-model")
        self.assertEqual(r.blocks[0].text, "ok")
        self.assertTrue(seen, "no request was made")
        self.assertIsNotNone(seen[0], "the request has no timeout: a silent provider would hang the run")
        self.assertLessEqual(seen[0], 180)

    def test_a_silent_provider_ends_as_an_error(self):
        import urllib.request
        from office import llm as L
        def boom(req, timeout=None, **k): raise TimeoutError("the read operation timed out")
        orig, orig_sleep = urllib.request.urlopen, L._sleep
        urllib.request.urlopen = boom; L._sleep = lambda s: None
        self.addCleanup(setattr, urllib.request, "urlopen", orig); self.addCleanup(setattr, L, "_sleep", orig_sleep)
        with self.assertRaises(L.LLMError) as ctx:
            L.OpenAICompatLLM().complete("be brief", [{"role": "user", "content": "hi"}], [], "some-model")
        self.assertIn("network error", str(ctx.exception))

    def test_a_goal_whose_provider_goes_silent_fails_instead_of_hanging(self):
        from office import llm as L, orchestrator
        class Silent:
            def complete(self, *a, **k): raise L.LLMError("network error: the read operation timed out")
        g = orchestrator.run_goal("Prepare my morning brief", Silent())
        # A provider that never answers is the transient case: the goal is queued and started again by the drain,
        # instead of being marked failed for something the person cannot act on. What this test guards is that it
        # does not hang, and that the report never repeats the provider's own words.
        self.assertEqual(g["status"], "queued")
        # The report is the customer's: it says the office is busy and never repeats the provider's wording.
        self.assertIn("busy", g["report"].lower())
        for word in ("network error", "quota", "provider", "UTC", "timed out"):
            self.assertNotIn(word, g["report"])

if __name__ == "__main__": unittest.main()
