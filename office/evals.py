"""Cheap deterministic quality checks per task + cost metrics. (An LLM-judge can be added behind the same interface.)"""
import re, time
from . import config, db, llm

URL = re.compile(r"https?://\S+")
PLACEHOLDER = re.compile(r"lorem ipsum|\[insert|\[your |\bTODO\b|\bTBD\b|<placeholder>", re.I)
# role -> {check name: regex the deliverable must contain}. Cheap structure checks, not a judge of quality.
ROLE_CHECKS = {
    "Product Manager": {"has_acceptance_criteria": r"acceptance criteria", "has_scope": r"scope"},
    "Copywriter": {"has_variants": r"(?m)^\s*(\d+[.)]|[-*])\s+\S", "has_recommendation": r"recommend"},
    "Video Editor": {"has_shot_table": r"\|.*\|", "has_timing": r"\d\s*s\b|\d+\s*-\s*\d+\s*s|seconds"},
    "Ads Reviewer": {"has_priorities": r"high|medium|low|priorit"},
    "AI Researcher": {"separates_confidence": r"confiden|unverified|assum|confirmed"},
}

def check_task(task, owner):
    out = task.get("output") or ""
    checks = {"completed": task["status"] == "done", "non_empty": len(out.strip()) > 0, "substantive": len(out.strip()) >= 40}
    if owner["role"] == "AI Researcher" and config.web_available(): checks["has_sources"] = bool(URL.search(out))
    for name, rx in ROLE_CHECKS.get(owner["role"], {}).items(): checks[name] = bool(re.search(rx, out, re.I))
    checks["no_placeholder_text"] = not PLACEHOLDER.search(out)
    # A file name another task in the same goal already uses is not proof this task produced its own work: the
    # owner cannot tell the two apart, so the check says so rather than counting the artefact twice.
    art, gid = task.get("artefact"), task.get("goal_id")
    if art and gid:
        others = [t for t in db.list_tasks(gid) if t["id"] != task["id"]]
        checks["unique_artefact"] = not any(o.get("artefact") == art for o in others)
    score = round(sum(checks.values()) / len(checks), 2)
    db.add_eval(task["id"], score, checks)
    return score, checks

def failed_checks(checks): return [k for k, v in checks.items() if not v]

def feedback_for(checks):
    """Turn failed automatic checks into plain feedback the owner can act on."""
    hints = {"completed": "the task did not finish", "non_empty": "the output was empty", "substantive": "the output is too short; give a complete deliverable",
             "has_sources": "cite sources with title and URL", "has_acceptance_criteria": "add an Acceptance criteria checklist", "has_scope": "state the scope",
             "has_variants": "give several numbered options", "has_recommendation": "recommend one option and say why", "has_shot_table": "use a shot table",
             "has_timing": "give timing for each shot", "has_priorities": "prioritise findings (High, Medium, Low)",
             "separates_confidence": "separate confirmed facts from assumptions and state your confidence", "no_placeholder_text": "remove placeholder text such as TODO, TBD or [insert ...]",
             "unique_artefact": "give this deliverable its own file name; another task in this goal already uses that one"}
    return "Automatic quality check found problems: " + "; ".join(hints.get(k, k) for k in failed_checks(checks)) + "."

def cost(i, o): return round(i / 1e6 * config.price_in() + o / 1e6 * config.price_out(), 4)

def calls_today():
    """Model calls this office has made since UTC midnight, which is when the provider's free quota resets.

    One definition, because two of them drifted apart the moment the number started to matter: the header shows
    this count against the budget, and the goal path refuses at the same count."""
    day0 = time.time() - time.time() % 86400
    return db.q1("SELECT COALESCE(SUM(steps),0) n FROM runs WHERE created_at>=?", (day0,))["n"]


def day_start(when=None):
    """Midnight today in the office's own timezone, as an epoch second.

    The server runs in UTC. Counting "today" from UTC midnight put the work done between midnight and 2am in Cairo
    into yesterday's row, so the day's numbers were wrong for the first hours of every day the customer was awake.
    Falls back to the server's midnight only when the timezone database is missing on the image.
    """
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime.fromtimestamp(when if when is not None else time.time(), ZoneInfo(config.TZ))
        return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    except Exception:
        return time.mktime(time.strptime(time.strftime("%Y-%m-%d", time.localtime(when)), "%Y-%m-%d"))


def metrics():
    per = [{**r, "cost_usd": cost(r["i"], r["o"])} for r in db.usage_by_employee()]
    by_status = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM tasks GROUP BY status")}
    ev = db.eval_summary()
    calls = calls_today()
    # Capacity, counted from the tables rather than estimated: what one completed task costs in provider calls, and
    # how many tasks needed a second run. The capacity model quotes these two numbers, so they are observed facts.
    done = db.q1("SELECT COUNT(*) n FROM tasks WHERE status='done'")["n"]
    steps = db.q1("SELECT COALESCE(SUM(steps),0) n FROM runs")["n"]
    reworked = db.q1("SELECT COUNT(*) n FROM (SELECT task_id FROM runs GROUP BY task_id HAVING COUNT(*)>1) AS r")["n"]
    # A goal that has been waiting in the queue for more than a day is a finding, not a thing to leave quietly:
    # the queue is drained at boot and every few minutes, so a day in the queue means the drain is not running.
    stale = db.q1("SELECT COUNT(*) n FROM goals WHERE status='queued' AND created_at < ?",
                  (time.time() - 86400,))["n"]
    # The daily row, from the tables. It answers the four questions a person asks about a day of this office: how
    # many goals were asked for, how many finished with nothing left over, how many files came out, and how many of
    # those files belong to work that is still open. Counting "done" alone hid the difference between a goal that
    # finished and a goal that produced a file and then could not be proven.
    day = day_start()
    goals_today = db.q1("SELECT COUNT(*) n FROM goals WHERE created_at >= ?", (day,))["n"]
    clean = db.q1("SELECT COUNT(*) n FROM goals g WHERE g.created_at >= ? AND g.status='done' AND NOT EXISTS "
                  "(SELECT 1 FROM tasks t WHERE t.goal_id=g.id AND t.status<>'done')", (day,))["n"]
    files_today = db.q1("SELECT COUNT(*) n FROM tasks WHERE artefact IS NOT NULL AND artefact<>'' AND created_at >= ?",
                        (day,))["n"]
    files_open = db.q1("SELECT COUNT(*) n FROM tasks WHERE artefact IS NOT NULL AND artefact<>'' AND status<>'done'")["n"]
    # The row a person compares day to day: goals asked for, goals that finished, what a finished goal cost in
    # calls, and which provider said no and how often. Without it every morning re-derives the same numbers by hand,
    # and a provider that refuses all day looks exactly like a quiet one.
    completed_today = db.q1(
        "SELECT COUNT(*) n FROM goals g WHERE g.status='done' AND g.created_at >= ? AND EXISTS "
        "(SELECT 1 FROM tasks t WHERE t.goal_id=g.id AND t.updated_at >= ?)", (day, day))["n"]
    steps_today = db.q1("SELECT COALESCE(SUM(steps),0) n FROM runs WHERE created_at >= ?", (day,))["n"]
    # From the database, so a deploy does not turn a day of refusals into a quiet day. The router's in-memory list is
    # merged in for the refusals that happened since the last write.
    try:
        refusals = dict(db.refusals_since(day))
        for row in (getattr(llm, "PROVIDER_ERRORS", []) or []):
            if (row.get("ts") or 0) >= day:
                p = row.get("provider") or "?"
                refusals[p] = refusals.get(p, 0) + 1
    except Exception:
        refusals = {}
    return {"employees": per, "tasks_by_status": by_status, "eval_avg": round(ev["avg"], 2), "evals": ev["n"],
            "queued_over_a_day": stale,
            # The last time the resume loop ran and what it saw. A parked task's page says it comes back by itself;
            # without this line nobody can tell a loop that is not running from a loop that runs and sees nothing.
            "last_resume": (db.q1("SELECT v FROM meta WHERE k='last_resume'") or {}).get("v", ""),
            "today": {"goals": goals_today, "goals_started": goals_today, "goals_completed": completed_today,
                      "clean_completions": clean,
                      "calls_per_completed_goal": (round(steps_today / completed_today, 2) if completed_today else None),
                      "refusals_by_provider": refusals,
                      # The ceiling beside the spend. "50 of 50" is a stop the office chose; a bare count read as a
                      # provider refusal for a whole morning on 19 Dec, and the two numbers together cannot.
                      "provider_calls": {p["provider"]: {"spent": p.get("spent_today"), "daily": p.get("daily")}
                                         for p in (llm.provider_report() or [])},
                      "artefacts": files_today, "artefacts_open": files_open,
                      # Plans answered from the store instead of bought. It is the number that says whether the
                      # cache is doing anything: a repeated goal should cost no plan call at all.
                      "plan_cache_hits": db.plan_cache_hits_since(day),
                      # Where the calls went, so a reduction has a target instead of a guess: a plan, a review, a
                      # task's own steps. Counted per request, not per provider attempt.
                      "calls_by_phase": llm.phase_calls(),
                      "calls_per_completed_task": (round(steps / done, 2) if done else None)},
            "completed_tasks": done, "reworked_tasks": reworked,
            "calls_per_completed_task": (round(steps / done, 2) if done else None),
            "total_cost_usd": round(sum(p["cost_usd"] for p in per), 4), "llm_calls_today": calls, "daily_limit": config.daily_limit(),
            # The provider's own remaining count for the key, or None when it has not told us. The header prefers it,
            # because it is the number that actually decides whether the next call works.
            "provider_calls_left": llm.PROVIDER_CALLS_LEFT,
            # Which providers the chain has taken out, and why: a provider that failed every call in a row is a
            # delay on every request, and the operator should see it without reading a log.
            "provider_health": llm.provider_health(),
            # What share of the calls was work. A goal needs about ten productive calls; if a completed task costs
            # sixty, the difference is visible here rather than guessed at.
            "calls_by_outcome": llm.calls_by_outcome(),
            # Why the last model calls failed, in the provider's own words. The customer never sees this text; the
            # person who runs the install does, and without it "the office is busy" is unfalsifiable.
            "last_llm_errors": list(getattr(llm, "LAST_ERRORS", []))[-5:],
            # Every provider's own refusal, including the ones the router recovered from by moving to the next
            # provider. Without this, a key that hit its daily wall at 91 calls looked like nothing happened.
            "last_provider_errors": list(getattr(llm, "PROVIDER_ERRORS", []))[-8:],
            # The last planning reply, verbatim, from the database so a deploy cannot erase it.
            "last_plan_reply": (db.q1("SELECT v FROM meta WHERE k='last_plan_reply'") or {}).get("v", ""),
            "last_plan_stop": (db.q1("SELECT v FROM meta WHERE k='last_plan_stop'") or {}).get("v", ""),
            "last_plan_crash": (db.q1("SELECT v FROM meta WHERE k='last_plan_crash'") or {}).get("v", ""),
            # The last provider refusal, from the database: a restart used to erase the only record of why a run
            # stopped, and the operator was left with "the office is busy" and nothing else.
            "last_refusal": (db.q1("SELECT v FROM meta WHERE k='last_refusal'") or {}).get("v", ""),
            # The ceilings this process actually loaded, so a setting changed on the host can be read from outside
            # instead of inferred from a task failing. An env change that did not apply looks exactly like one that
            # did, until someone reads the number the code is using.
            "limits": {"max_tokens_per_run": config.MAX_TOKENS_PER_RUN, "max_steps": config.MAX_STEPS,
                       "max_tool_result_chars": config.MAX_TOOL_RESULT_CHARS,
                       "max_history_chars": config.MAX_HISTORY_CHARS,
                       "large_request_tokens": config.LARGE_REQUEST_TOKENS,
                       "daily_request_limit": config.daily_limit()},
            # The models the key can actually use, so a 404 model_not_found has an answer next to it.
            "provider_models": list(getattr(llm, "provider_models", lambda: [])()),
            "last_plan_errors": list(getattr(__import__("office.orchestrator", fromlist=["PLAN_ERRORS"]), "PLAN_ERRORS", []))[-3:],
            "note": "cost uses USD_PER_MTOK_* env assumptions"}




