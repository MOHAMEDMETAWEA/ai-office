import json, time, unittest
from office import agents, config, db, doctor, evals, llm as L, orchestrator, tools
from office.llm import LLMError, OpenAICompatLLM, text_resp, tool_resp, to_openai_messages, to_openai_tools
from tests.helpers import FakeOpenRouter, fresh, or_msg

CAT = [  # catalogue: paid, free-no-tools, free+tools (2), free by pricing only
    {"id": "big/paid-model", "context_length": 200000, "pricing": {"prompt": "0.000003", "completion": "0.000015"}, "supported_parameters": ["tools"]},
    {"id": "x/free-notools:free", "context_length": 100000, "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["temperature"]},
    {"id": "meta/llama-3.3-70b-instruct:free", "context_length": 131072, "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["tools", "temperature"]},
    {"id": "openai/gpt-oss-20b:free", "context_length": 131072, "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["tools"]},
    {"id": "acme/free-by-price", "context_length": 8000, "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["tools"]},
]

class OR(unittest.TestCase):
    def setUp(self):
        fresh(); self.saved = {k: getattr(config, k) for k in ("LLM_PROVIDER", "LLM_MODEL", "OPENAI_BASE_URL", "OPENROUTER_API_KEY", "MAX_RPM", "DAILY_REQUEST_LIMIT")}
        config.LLM_PROVIDER, config.OPENROUTER_API_KEY, config.MAX_RPM = "openrouter", "sk-or-test", 0
        self.sleeps = []; self.addCleanup(setattr, L, "_sleep", L._sleep); L._sleep = self.sleeps.append
        L._catalog.update(t=0.0, ids=[]); L._sticky["model"] = None; L._limiter.update(rpm=None, obj=None)
    def tearDown(self):
        for k, v in self.saved.items(): setattr(config, k, v)
    def serve(self, script, catalog=None):
        f = FakeOpenRouter(script, catalog or CAT); self.addCleanup(f.close); config.OPENAI_BASE_URL = f.url; return f

    def test_message_and_tool_conversion(self):
        msgs = [{"role": "user", "content": "hi"},
                {"role": "assistant", "content": [{"type": "text", "text": "thinking"}, {"type": "tool_use", "id": "t1", "name": "remember", "input": {"note": "x"}}, {"type": "tool_use", "id": "t2", "name": "recall", "input": {"query": "y"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "Saved."}, {"type": "tool_result", "tool_use_id": "t2", "content": "none"}]},
                {"role": "assistant", "content": [{"type": "text", "text": "done"}]}]
        o = to_openai_messages("SYS", msgs)
        self.assertEqual([m["role"] for m in o], ["system", "user", "assistant", "tool", "tool", "assistant"])
        self.assertEqual(o[2]["tool_calls"][0], {"id": "t1", "type": "function", "function": {"name": "remember", "arguments": '{"note": "x"}'}})
        self.assertEqual((o[3]["tool_call_id"], o[4]["tool_call_id"]), ("t1", "t2")); self.assertEqual(o[2]["content"], "thinking")
        spec = tools.specs_for(db.employee_by_role("AI Researcher")) + [{"name": "remember", "description": "d", "input_schema": {"type": "object", "properties": {}}}]
        t = to_openai_tools([{"type": "web_search_20250305", "name": "web_search"}] + spec[-1:])       # server tool dropped
        self.assertEqual(len(t), 1); self.assertEqual(t[0]["type"], "function"); self.assertEqual(t[0]["function"]["parameters"]["type"], "object")

    def test_full_agent_run_with_tool_calls(self):
        f = self.serve([or_msg(None, [("load_skill", {"name": "copywriting-style"})], "tool_calls", 30, 8), or_msg("Headline: Wake up bold.", pt=50, ct=9)])
        config.LLM_MODEL = "meta/test-model"; sara = db.employee_by_role("Copywriter")
        r = agents.run_agent(sara, "write a headline", OpenAICompatLLM(), db.create_goal("g"))
        self.assertEqual((r.status, r.text, r.steps, r.input_tokens, r.output_tokens), ("ok", "Headline: Wake up bold.", 2, 80, 17))
        q1, q2 = f.requests[0], f.requests[1]
        self.assertEqual(q1["path"], "/api/v1/chat/completions"); self.assertEqual(q1["headers"]["authorization"], "Bearer sk-or-test")
        self.assertEqual(q1["body"]["model"], "meta/test-model"); self.assertEqual(q1["body"]["messages"][0]["role"], "system")
        self.assertEqual(q1["body"]["tools"][0]["function"]["name"], "load_skill"); self.assertIn("tools", q2["body"])        # tools on EVERY request
        self.assertEqual([m["role"] for m in q2["body"]["messages"]], ["system", "user", "assistant", "tool"])
        self.assertIn("Copywriting style", q2["body"]["messages"][3]["content"])

    def test_robust_parsing(self):
        self.serve([or_msg("<think>secret reasoning</think>Final answer"), or_msg(None, [("remember", "{not json")], "tool_calls"), or_msg("cut off", finish="length"),
                    or_msg(None, None), (200, {"error": {"message": "upstream exploded"}})])
        o = OpenAICompatLLM(); m = lambda: o.complete("s", [{"role": "user", "content": "x"}], [], "m/x")
        self.assertEqual(m().blocks[0].text, "Final answer")
        r = m(); self.assertEqual((r.stop_reason, r.blocks[0].input), ("tool_use", {}))             # bad JSON args -> {} (tool reports missing arg)
        self.assertEqual(m().stop_reason, "max_tokens"); self.assertEqual(m().blocks[0].text, "")   # empty reply tolerated
        with self.assertRaises(LLMError) as c: m()
        self.assertIn("upstream exploded", str(c.exception))

    def test_free_tool_model_discovery_and_auto_fallback(self):
        f = self.serve([(404, {"error": {"message": "No endpoints found that support tool use"}}), or_msg("ok from second", pt=5, ct=5)])
        ids = L.free_tool_models(f.url); self.assertEqual(ids, ["openai/gpt-oss-20b:free", "meta/llama-3.3-70b-instruct:free", "acme/free-by-price"])   # paid & no-tools excluded
        config.LLM_MODEL = "auto-free"
        r = OpenAICompatLLM().complete("s", [{"role": "user", "content": "x"}], [], "auto-free"); self.assertEqual(r.blocks[0].text, "ok from second")
        posts = [q for q in f.requests if q["method"] == "POST"]; self.assertEqual([p["body"]["model"] for p in posts], ["openai/gpt-oss-20b:free", "meta/llama-3.3-70b-instruct:free"])
        self.assertEqual(L._sticky["model"], "meta/llama-3.3-70b-instruct:free")               # remembers what worked
        self.assertEqual(sum(q["method"] == "GET" for q in f.requests), 1)                       # catalogue cached

    def test_explicit_model_never_silently_swapped(self):
        f = self.serve([(404, {"error": {"message": "model not found"}})])
        with self.assertRaises(LLMError) as c: OpenAICompatLLM().complete("s", [{"role": "user", "content": "x"}], [], "typo/model:free")
        self.assertIn("HTTP 404", str(c.exception)); self.assertEqual(len([q for q in f.requests if q["method"] == "POST"]), 1)

    def test_retry_429_then_success_and_exhaustion_message(self):
        self.serve([(429, {"error": {"message": "slow down"}}), (429, {"error": {}}), or_msg("finally")])
        r = OpenAICompatLLM().complete("s", [{"role": "user", "content": "x"}], [], "m/x"); self.assertEqual(r.blocks[0].text, "finally")
        # The pauses are short and they grow; the exact seconds carry jitter now so that parked tasks do not all wake
        # on the same second, so the property is asserted instead of the old fixed [3, 8].
        self.assertEqual(len(self.sleeps), 2)
        self.assertTrue(all(3 <= x <= 4.5 for x in self.sleeps), self.sleeps)
        self.serve([(429, {"error": {"message": "daily"}})] * 4)
        # OpenRouter publishes that number, so its own client may quote it. Any other provider must not be told
        # another company's limit: the message names the provider instead.
        with self.assertRaises(LLMError) as c: OpenAICompatLLM(label="openrouter").complete("s", [{"role": "user", "content": "x"}], [], "m/x")
        self.assertIn("50 requests/day", str(c.exception))
        with self.assertRaises(LLMError) as c: OpenAICompatLLM(label="gemini").complete("s", [{"role": "user", "content": "x"}], [], "m/x")
        self.assertIn("rate limited by gemini", str(c.exception)); self.assertNotIn("OpenRouter", str(c.exception))
        self.serve([(401, {"error": {"message": "No auth"}})])
        with self.assertRaises(LLMError) as c: OpenAICompatLLM().complete("s", [{"role": "user", "content": "x"}], [], "m/x")
        self.assertIn("invalid API key", str(c.exception))

    def test_rate_limiter_spaces_requests(self):
        now = [1000.0]; lim = L._RateLimiter(2, clock=lambda: now[0]); waited = []
        L._sleep = lambda s: (waited.append(round(s, 1)), now.__setitem__(0, now[0] + s))
        for _ in range(3): lim.acquire()
        self.assertEqual(len(waited), 1); self.assertGreaterEqual(waited[0], 59.9)               # 3rd call waits for the window
        L._RateLimiter(0).acquire()                                                              # 0 = disabled, never blocks

    def test_free_model_defaults(self):
        config.LLM_MODEL = "auto-free"; config.MAX_RPM = -1; config.DAILY_REQUEST_LIMIT = -1
        self.assertEqual((config.rpm_limit(), config.daily_limit(), config.web_available()), (18, 50, False))
        self.assertEqual(config.rpm_limit("openai/gpt-4o"), 0); config.MAX_RPM = 5; self.assertEqual(config.rpm_limit(), 5)
        config.LLM_PROVIDER = "anthropic"; self.assertEqual((config.daily_limit(), config.web_available()), (0, True))

    def test_no_web_researcher_is_honest_and_metrics_show_quota(self):
        sys_prompt = agents.build_system(db.employee_by_role("AI Researcher")); self.assertIn("NO live web access", sys_prompt)
        config.LLM_PROVIDER = "anthropic"; self.assertNotIn("NO live web access", agents.build_system(db.employee_by_role("AI Researcher")))
        config.LLM_PROVIDER = "openrouter"; config.LLM_MODEL = "auto-free"; config.DAILY_REQUEST_LIMIT = -1
        orchestrator.run_goal("Launch coffee brand", __import__("office.llm", fromlist=["MockLLM"]).MockLLM())
        m = evals.metrics(); self.assertGreater(m["llm_calls_today"], 5); self.assertEqual(m["daily_limit"], 50); self.assertEqual(m["total_cost_usd"], 0)
        r = db.q("SELECT details FROM evals e JOIN tasks t ON t.id=e.task_id WHERE t.owner_id=?", (db.employee_by_role("AI Researcher")["id"],))[0]["details"]
        self.assertNotIn("has_sources", r)                                                       # not penalised for lacking live web

    def test_doctor_with_openrouter(self):
        # The planner answers with one JSON reply now, not a create_task tool call per task.
        plan = or_msg(json.dumps({"tasks": [{"owner": "Copywriter", "title": "Slogan", "description": "one slogan"}]}))
        script = [or_msg("pong"), or_msg(None, [("remember", {"note": "doctor check"})], "tool_calls"), or_msg("done"),     # basic, tool round trip
                  plan, or_msg("planned"), or_msg("Wake up bold."), or_msg("Report: delivered.")]                          # mini goal (no web check on openrouter)
        self.serve(script); config.LLM_MODEL = "m/x"
        res = doctor.run_checks(L.get_llm(), "m/x"); self.assertEqual([(r[0].split()[0], r[1]) for r in res], [("plain", True), ("tool-use", True), ("mini", True)], res)

    def test_models_cli_lists_free_tool_models(self):
        import io, contextlib
        from office import models
        f = self.serve([]); buf = io.StringIO()
        with contextlib.redirect_stdout(buf): models.main()
        out = buf.getvalue(); self.assertIn("openai/gpt-oss-20b:free", out); self.assertNotIn("big/paid-model", out); self.assertNotIn("notools", out)

    def test_full_goal_through_http_server_and_provider(self):
        import http.client, json, threading
        from office import server
        def smart(body):
            msgs = body["messages"]; sysm = msgs[0]["content"]; first = next(m["content"] for m in msgs if m["role"] == "user"); n_tool = sum(m["role"] == "tool" for m in msgs)
            if first.startswith("PLAN:"):      # the planner call has its own system line, not the role's
                return or_msg(json.dumps({"tasks": [
                    {"owner": "Copywriter", "title": "Slogan", "description": "Write a slogan"},
                    {"owner": "Video Editor", "title": "Storyboard", "description": "3 shots"}]}))
            if "Role: General Manager" in sysm: return or_msg("CEO report: delivered both items.")
            # The file has to clear the proof gate (40 non-space characters), or the task is unproven and this test
            # measures the gate instead of the HTTP path it is about.
            body = "Deliverable: " + first.splitlines()[0] + "\n\nWith the detail an owner needs to act on it today."
            # Two tools in one turn, so the parallel-tool-result path this test covers is still exercised now that
            # planning no longer sends two create_task calls together.
            if n_tool == 0: return or_msg(None, [("remember", {"note": "working on " + first.splitlines()[0][:40]}),
                                                 ("write_file", {"name": "deliverable.md", "content": body})], "tool_calls")
            return or_msg("Deliverable: " + first.splitlines()[0])
        f = self.serve(smart); config.LLM_MODEL = "acme/paid-model"
        srv = server.make_server("127.0.0.1", 0); threading.Thread(target=srv.serve_forever, daemon=True).start(); self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        def call(m, path, body=None):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=15); c.request(m, path, json.dumps(body) if body is not None else None); r = c.getresponse(); d = json.loads(r.read()); c.close(); return r.status, d
        s, r = call("POST", "/api/goals", {"text": "Launch a campaign"}); self.assertEqual(s, 202)
        end = time.time() + 15
        while time.time() < end:
            g = call("GET", "/api/goals/" + r["goal_id"])[1]
            if g["status"] in ("done", "needs_attention"): break
            time.sleep(0.1)
        self.assertEqual(g["status"], "done"); self.assertEqual(sorted(t["title"] for t in g["tasks"]), ["Slogan", "Storyboard"])
        # The goal's report is derived from the rows; the reviewer's prose lives beside it.
        self.assertIn("2 of 2 tasks finished", g["report"]); self.assertIn("delivered both", g.get("review") or ""); self.assertTrue(all(t["output"].startswith("Deliverable: Overall goal:") for t in g["tasks"]))
        posts = [q["body"] for q in f.requests if q["method"] == "POST"]
        two_tools = [b for b in posts if sum(m["role"] == "tool" for m in b["messages"]) == 2]; self.assertTrue(two_tools)     # parallel tool results returned together
        self.assertTrue(all(b["messages"][0]["role"] == "system" for b in posts))
        s, m = call("GET", "/api/metrics"); self.assertEqual(m["total_cost_usd"], 0); self.assertGreaterEqual(m["llm_calls_today"], 4)

if __name__ == "__main__": unittest.main()
