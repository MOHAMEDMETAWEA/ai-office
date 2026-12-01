import json, os, threading, unittest
from office import agents, config, db, seed, skillkit, skills, tools
from office.llm import ScriptedLLM, tool_resp, text_resp
from tests.helpers import fresh

NEW = ["rag-eval-designer", "eval-driven-prompt-iteration", "agent-architecture-review", "agent-threat-model",
       "llm-cost-optimizer", "dataset-quality-audit", "log-triage-debugging", "skill-publish-readiness"]

RAG = "\n".join([
    '{"query_id":"q1","relevant":["d1","d4"],"retrieved":["d4","d9","d1"]}',
    '{"query_id":"q2","relevant":["d2"],"retrieved":["d5","d6","d2","d7"]}',
    '{"query_id":"q3","relevant":[],"retrieved":["d8"]}',
])

CSV = "\n".join([
    "id,name,email,price,label,churn",
    "1,Alice,alice@example.com,10,yes,0",
    "2,Bob,bob@example.com,20,yes,0",
    "3,Cara,cara@example.com,-5,no,1",
    "3,Cara,cara@example.com,-5,no,1",
    "4,Dan,dan@example.com,15,no,1,extra",
])

LOG = "\n".join([
    "2026-12-01T09:58:01Z INFO starting worker pool size=4",
    "2026-12-01T10:00:01Z INFO handled request /a in 12ms",
    "2026-12-01T10:00:02Z ERROR DatabaseTimeout: could not connect to db-1 after 30s",
    "Traceback (most recent call last):",
    "ConnectionError: connection refused",
    "2026-12-01T10:00:03Z ERROR DatabaseTimeout: could not connect to db-1 after 30s",
    "2026-12-01T10:00:04Z ERROR DatabaseTimeout: could not connect to db-1 after 30s",
    "2026-12-01T10:06:00Z WARN queue depth 950 exceeds threshold",
])

COST = json.dumps({
    "requests_per_month": 100000, "avg_input_tokens": 1000, "avg_output_tokens": 200,
    "price_in_per_mtok": 2.0, "price_out_per_mtok": 8.0, "retry_rate": 0.1, "input_reduction": 0.5,
    "cache": {"cacheable_fraction_of_input": 0.5, "hit_rate": 1.0, "read_price_per_mtok": 0.2},
    "batch": {"share": 0.5, "discount": 0.5},
    "finetune": {"one_time_cost": 1000, "monthly_extra": 10, "price_in_per_mtok": 0.5, "price_out_per_mtok": 1.0},
})

class Install(unittest.TestCase):
    def setUp(self): fresh()

    def test_eight_skills_installed_with_loader_safe_descriptions(self):
        have = skills.list_skills()
        for n in NEW:
            self.assertIn(n, have, n)
            self.assertTrue(80 <= len(have[n]) <= 200, (n, len(have[n])))     # write_skill truncates at 200
            body = skills.load(n)
            self.assertTrue(3000 < len(body) < skills.MAX_BODY, (n, len(body)))
            self.assertNotIn("version:", body[:400])
            self.assertNotIn("---", body[:5])

    def test_assigned_to_a_role_that_can_load_it(self):
        emps = db.list_employees()
        for n in NEW:
            owners = [e for e in emps if n in (e.get("skills") or [])]
            self.assertTrue(owners, n)
            for e in owners: self.assertIn("load_skill", e["tools"])

    def test_every_new_skill_passes_the_pack_linter(self):
        for n in NEW:
            r = skillkit.lint(n)
            self.assertEqual((r["errors"], r["warnings"], r["exit_code"]), (0, 0, 0), (n, r["text"][:800]))

    def test_reference_notes_are_listed_and_readable(self):
        for n in NEW:
            files = skills.list_files(n)
            refs = [f for f in files if f.startswith("references/")]
            self.assertGreaterEqual(len(refs), 2, n)
            for f in refs: self.assertGreater(len(skills.read_file(n, f)), 200, f)
        self.assertIn("unanswerable", skills.read_file("rag-eval-designer", "references/golden-set-guide.md"))

    def test_read_file_refuses_traversal_scripts_and_missing(self):
        for bad in ("../office/skills.py", "references/../../office/db.py", "scripts/profile_csv.py", "SKILL.md",
                    "references/nope.md", "references/leakage-checklist.md/../../x.md", ""):
            with self.assertRaises(ValueError): skills.read_file("dataset-quality-audit", bad)

    def test_bodies_only_name_real_tools(self):
        known = set(tools.REGISTRY) | {"web_search"}
        for n in NEW:
            body = skills.load(n)
            for name in ("run_skill_script", "load_skill_file", "lint_skill", "load_skill"):
                if f"`{name}`" in body: self.assertIn(name, known, (n, name))
            self.assertNotIn("If your agent cannot run files from the skill folder", body)

    def test_docs_page_covers_every_skill_and_script(self):
        from pathlib import Path
        doc = (Path(__file__).resolve().parent.parent / "docs" / "ai-engineer-toolkit.md").read_text("utf8")
        for n in NEW: self.assertIn(n, doc, n)
        for name in skillkit.SCRIPTS: self.assertIn(name, doc, name)
        self.assertIn("lint_skill", doc)
        readme = (Path(__file__).resolve().parent.parent / "README.md").read_text("utf8")
        self.assertIn("docs/ai-engineer-toolkit.md", readme)
        self.assertIn("39 bundled skills", readme)

    def test_input_and_inline_scores_are_not_both_accepted(self):
        with self.assertRaises(ValueError): skillkit.run("paired_compare", "{}", ["--a", "1", "--b", "1"])

    def test_migration_adds_new_skills_once_and_leaves_tools_alone(self):
        e = db.employee_by_role("Copywriter")
        db.x("UPDATE employees SET skills=? WHERE id=?", (json.dumps(["copywriting-style"]), e["id"]))
        db.x("DELETE FROM meta")
        before = db.get_employee(e["id"])["tools"]
        seed.seed()
        e = db.get_employee(e["id"])
        self.assertEqual(e["tools"], before)                     # migration never changes tools
        karim = db.employee_by_role("AI Researcher")
        self.assertIn("rag-eval-designer", karim["skills"])

class Scripts(unittest.TestCase):
    """Numbers below are computed by hand from the fixtures, not copied from the scripts' own output."""

    def test_rag_metrics_matches_hand_computation(self):
        out = skillkit.run("rag_metrics", RAG, ["--k", "1,3"])
        self.assertIn("2 evaluated, 1 unanswerable", out)
        for line in ("| mrr | 0.667 |", "| map | 0.583 |", "| hit@1 | 0.500 |", "| recall@1 | 0.250 |",
                     "| precision@1 | 0.500 |", "| ndcg@1 | 0.500 |", "| recall@3 | 1.000 |",
                     "| precision@3 | 0.500 |", "| ndcg@3 | 0.710 |"):
            self.assertIn(line, out, line)

    def test_paired_compare_matches_hand_computation(self):
        out = skillkit.run("paired_compare", "", ["--a", "1,0,1,1,0", "--b", "1,1,1,1,0"])
        self.assertIn("Improvement of B over A (mean): +0.2000", out)
        self.assertIn("B wins 1, A wins 0, ties 4", out)
        self.assertIn("exact McNemar p = 1.0000", out)
        self.assertIn("Effect size (paired Cohen's dz): 0.45", out)
        self.assertIn("Too few examples (n=5)", out)

    def test_paired_compare_detects_a_clear_difference(self):
        a, b = ",".join(["0"] * 40), ",".join(["1"] * 40)
        out = skillkit.run("paired_compare", "", ["--a", a, "--b", b])
        self.assertIn("Improvement of B over A (mean): +1.0000", out)
        self.assertIn("B is better than A", out)

    def test_cost_model_matches_hand_computation(self):
        out = skillkit.run("cost_model", COST)
        self.assertIn("Baseline: $396.00/month", out)
        self.assertIn("| Trim input (input_reduction) | $286.00 |", out)
        self.assertIn("| Prompt caching | $297.00 |", out)
        self.assertIn("| Batch / async share | $297.00 |", out)
        self.assertIn("Cost with the fine-tuned model: $87.00/month", out)
        self.assertIn("payback in 3.2 months", out)

    def test_cost_model_sample_without_input_is_labelled_illustrative(self):
        out = skillkit.run("cost_model")
        self.assertIn("ILLUSTRATIVE", out)
        self.assertIn("requests_per_month", out)

    def test_profile_csv_finds_leakage_pii_negatives_and_duplicates(self):
        out = skillkit.run("profile_csv", CSV, ["--target", "label"])
        for finding in ("rows (20.0%) have a different number of fields", "possible leakage or a duplicate of the label",
                        "look like email addresses", "negative values in a column that normally cannot be negative",
                        "fully duplicated rows"):
            self.assertIn(finding, out, finding)

    def test_log_summarizer_templates_burst_and_new_signal(self):
        out = skillkit.run("log_summarizer", LOG)
        self.assertIn("3x [ERROR] DatabaseTimeout: could not connect to db-<n> after <n>s", out)
        self.assertIn("- Levels: ERROR 3, WARN 1, INFO 2", out)
        self.assertIn("2026-12-01 10:00:00       3", out)          # one 60s burst bucket with all three errors
        self.assertIn("DatabaseTimeout x3, ConnectionError x1", out)

    def test_bad_requests_are_rejected_with_a_clear_message(self):
        with self.assertRaises(ValueError): skillkit.run("nope", "x")
        with self.assertRaises(ValueError): skillkit.run("rag_metrics", "   ")
        with self.assertRaises(ValueError): skillkit.run("rag_metrics", RAG, ["--k; rm -rf /"])
        with self.assertRaises(ValueError): skillkit.run("rag_metrics", RAG, ["--k"])
        with self.assertRaises(ValueError): skillkit.run("profile_csv", CSV, ["--target", "../../etc/passwd"])
        with self.assertRaises(ValueError): skillkit.run("log_summarizer", LOG, ["--min-level", "SHOUT"])
        with self.assertRaises(ValueError): skillkit.run("profile_csv", "x" * (skillkit.MAX_INPUT + 1))

    def test_child_process_gets_no_office_secrets(self):
        env = skillkit._env("/tmp")
        self.assertEqual(set(env), {"PATH", "HOME", "LC_ALL", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE"})
        for key in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "OFFICE_TOKEN", "OPENAI_API_KEY"):
            self.assertNotIn(key, env)

    def test_only_scripts_shipped_with_the_app_can_run(self):
        for name, spec in skillkit.SCRIPTS.items():
            p = skillkit._path(spec).resolve()
            self.assertTrue(p.is_file(), p)
            self.assertTrue(str(p).startswith(str(skills.BUNDLED.resolve())), name)
        # a script dropped into the office's own skills folder is not runnable: only the allow-list is
        (skills._dir() / "dataset-quality-audit").mkdir(parents=True, exist_ok=True)
        (skills._dir() / "dataset-quality-audit" / "scripts").mkdir(exist_ok=True)
        (skills._dir() / "dataset-quality-audit" / "scripts" / "evil.py").write_text("print('hi')")
        with self.assertRaises(ValueError): skillkit.run("evil", "x")

    def test_missing_script_file_is_an_error_not_a_crash(self):
        with self.assertRaises(ValueError): skillkit._exec(skills.BUNDLED / "nope" / "nope.py", [], "/tmp")

class ToolsAndApi(unittest.TestCase):
    def setUp(self): fresh()

    def test_tools_registered_and_grantable(self):
        for name in ("run_skill_script", "load_skill_file", "lint_skill"):
            self.assertIn(name, tools.REGISTRY); self.assertIn(name, tools.GRANTABLE)
        names = [s["name"] for s in tools.specs_for(db.employee_by_role("AI Researcher"))]
        self.assertIn("run_skill_script", names); self.assertIn("load_skill_file", names)

    def test_run_skill_script_tool_returns_the_report(self):
        ctx = tools.ToolContext(db.employee_by_role("Ads Reviewer"), None)
        out = tools.REGISTRY["run_skill_script"].fn(ctx, {"script": "paired_compare", "args": ["--a", "1,1", "--b", "0,1"]})
        self.assertIn("Paired comparison", out)
        self.assertIn("Error:", tools.REGISTRY["run_skill_script"].fn(ctx, {"script": "nope"}))

    def test_employee_without_the_grant_is_blocked(self):
        sara = db.employee_by_role("Copywriter"); gid = db.create_goal("x")
        calls = iter([tool_resp([("run_skill_script", {"script": "profile_csv", "input": CSV})]), text_resp("ok")])
        agents_run = agents.run_agent(sara, "go", ScriptedLLM(lambda s, m: next(calls)), gid)
        self.assertEqual(agents_run.status, "ok")
        res = [a["result_preview"] for a in db.q("SELECT * FROM audit_log WHERE tool='run_skill_script'")]
        self.assertTrue(res and "not permitted" in res[0])

    def test_load_skill_file_needs_the_skill_assigned(self):
        sara = tools.ToolContext(db.employee_by_role("Copywriter"), None)
        self.assertIn("not assigned", tools.REGISTRY["load_skill_file"].fn(sara, {"name": "rag-eval-designer", "path": "references/golden-set-guide.md"}))
        karim = tools.ToolContext(db.employee_by_role("AI Researcher"), None)
        self.assertIn("Golden", tools.REGISTRY["load_skill_file"].fn(karim, {"name": "rag-eval-designer", "path": "references/golden-set-guide.md"}))

    def test_lint_skill_tool_is_gated_and_works(self):
        karim = tools.ToolContext(db.employee_by_role("AI Researcher"), None)
        self.assertIn("do not have", tools.REGISTRY["lint_skill"].fn(karim, {"name": "all"}))
        nour = tools.ToolContext(db.employee_by_role("Skills Lead"), None)
        out = tools.REGISTRY["lint_skill"].fn(nour, {"name": "rag-eval-designer"})
        self.assertIn("errors: 0", out)

    def test_api_lists_files_for_a_skill(self):
        from office import server
        srv = server.make_server("127.0.0.1", 0); port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            import http.client
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10); c.request("GET", "/api/skills/rag-eval-designer")
            r = c.getresponse(); d = json.loads(r.read()); c.close()
            self.assertEqual(r.status, 200)
            self.assertIn("scripts/rag_metrics.py", d["files"])
            self.assertIn("references/judge-protocol.md", d["files"])
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10); c.request("GET", "/api/skills")
            r = c.getresponse(); cat = json.loads(r.read()); c.close()
            self.assertEqual(len(cat), 39)
        finally:
            srv.shutdown(); srv.server_close()

if __name__ == "__main__": unittest.main()
