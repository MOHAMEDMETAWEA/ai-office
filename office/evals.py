"""Cheap deterministic quality checks per task + cost metrics. (An LLM-judge can be added behind the same interface.)"""
import re, time
from . import config, db

URL = re.compile(r"https?://\S+")

def check_task(task, owner):
    out = task.get("output") or ""
    checks = {"completed": task["status"] == "done", "non_empty": len(out.strip()) > 0, "substantive": len(out.strip()) >= 40}
    if owner["role"] == "AI Researcher" and config.web_available(): checks["has_sources"] = bool(URL.search(out))
    score = round(sum(checks.values()) / len(checks), 2)
    db.add_eval(task["id"], score, checks)
    return score, checks

def cost(i, o): return round(i / 1e6 * config.price_in() + o / 1e6 * config.price_out(), 4)

def metrics():
    per = [{**r, "cost_usd": cost(r["i"], r["o"])} for r in db.usage_by_employee()]
    by_status = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM tasks GROUP BY status")}
    ev = db.eval_summary()
    day0 = time.time() - time.time() % 86400            # UTC midnight (OpenRouter free quota resets on the UTC day)
    calls = db.q1("SELECT COALESCE(SUM(steps),0) n FROM runs WHERE created_at>=?", (day0,))["n"]
    return {"employees": per, "tasks_by_status": by_status, "eval_avg": round(ev["avg"], 2), "evals": ev["n"],
            "total_cost_usd": round(sum(p["cost_usd"] for p in per), 4), "llm_calls_today": calls, "daily_limit": config.daily_limit(), "note": "cost uses USD_PER_MTOK_* env assumptions"}
