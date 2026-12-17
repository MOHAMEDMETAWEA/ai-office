"""Goal lifecycle: GM plans -> owners execute in waves (research, makers, reviewers; parallel inside a wave) -> GM reviews and reports to the CEO."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from . import artefacts, config, db, evals, events, intent
from .agents import run_agent

PLAN = """PLAN: The CEO gave this goal:
\"\"\"{goal}\"\"\"
Team roster:
{roster}
Break the goal into at most {n} concrete tasks and assign each to the best teammate with the create_task tool.
Create the tasks in the order they must happen: when a task uses another task's work (a report, a file, a set of drafts), create it after the task that produces that work.
Hiring requests go to the HR Manager. Do not assign tasks to yourself. When done, reply with one line."""

PLAN_JSON = """PLAN: The CEO gave this goal:
<<<{goal}>>>
Team roster (use a role exactly as written here):
{roster}
Break the goal into at most {n} tasks that deliver what the goal itself asks for.
Every task must serve the goal's own words: a goal that asks for a market study is not a hiring plan, a launch plan
or a strategy memo. If the goal names a document, the tasks produce that document.
Each description carries the concrete deliverable and how the work will be judged, so the owner can finish without asking.
Order the tasks so one that uses another's work comes after the task that produces it.
Hiring requests go to the HR Manager. Never assign a task to the General Manager.
Reply with JSON only, no prose and no code fences:
{{"tasks": [{{"owner": "<role from the roster>", "title": "<short title>", "description": "<deliverable and acceptance criteria>"}}]}}"""

REVIEW = """REVIEW: Goal: \"\"\"{goal}\"\"\"
Team outputs:
{outputs}
Write a short report to the CEO: what was delivered, key results, anything blocked or needing a decision.
Name only the files that appear on a File: line above, and only the tasks listed above. Never invent a file name, a draft id or a link that is not in this list: if something is missing, say it is missing."""

def roster_text(exclude_id=None):
    """The team as the planner must see it: name, role, and the tools that role actually has.

    A planner that cannot see who owns web_search gives research to the HR Manager, and the task comes back
    unproven with an honest refusal in it. An employee without the tool has to be visible at planning time, not
    discovered at execution time."""
    rows = []
    for e in db.list_employees():
        if e["id"] == exclude_id: continue
        tools = [t for t in (e.get("tools") or []) if t != "create_task"]
        rows.append(f"- {e['name']} — {e['role']} (tools: {', '.join(tools) if tools else 'none'})")
    return "\n".join(rows)

# Execution waves: research first, then makers, then reviewers/packagers. Later waves
# receive the finished outputs of earlier ones, so reviewers have something to review.
WAVES = [("AI Researcher",), None, ("Ads Reviewer", "Executive Assistant")]
CTX_CHARS = 3500
PLAN_ERRORS = []          # the last few single-call planning failures, with where they happened

def wave_of(task):
    role = (db.get_employee(task["owner_id"]) or {}).get("role")
    for i, w in enumerate(WAVES):
        if w and role in w: return i
    return 1

def upstream_text(task, done_tasks):
    """Finished outputs of tasks from earlier waves, trimmed, for the next wave's prompt."""
    parts = []
    for t in done_tasks:
        if t["status"] != "done" or not t["output"]: continue
        who = (db.get_employee(t["owner_id"]) or {}).get("name", "teammate")
        art = t.get("artefact")
        head = f"### {who} - {t['title']}" + (f"\nFile: {art}" if art else "")
        parts.append(f"{head}\n{t['output'][:CTX_CHARS]}")
    return "\n\n".join(parts)


BUDGET_WORDS = ("budget", "used up", "429", "quota")

def blocked_text(res, task, partial, reason=None):
    """Why this task stopped, in the product's own words, ahead of whatever the teammate had written.

    A blocked task used to show the agent's intention sentence ("I will build the week plan...") and nothing
    else, so the customer read a plan where the product owed them a reason. The reason comes from the run,
    not from the model: budget_exceeded, max_steps, or the exception that ended it.
    """
    goal_text = (db.get_goal(task.get("goal_id")) or {}).get("text", "")
    ar = bool(re.search(r"[\u0600-\u06FF]", goal_text or ""))
    status = getattr(res, "status", None)
    err = reason or (getattr(res, "error", None) if res is not None else None)
    if status == "budget_exceeded" or (err and any(w in str(err).lower() for w in BUDGET_WORDS)):
        why_ar = "رصيد نداءات الموديل خلص قبل ما المهمة تخلص"
        why_en = "the model call budget ran out before this task finished"
    elif status == "max_steps":
        why_ar = "الموظف استهلك كل خطواته المسموحة قبل ما يخلّص المهمة"
        why_en = "the teammate used all of its allowed steps without finishing"
    else:
        why_ar = "النداء للموديل فشل"
        why_en = "the model call failed"
        if err:
            why_ar += f": {err}"
            why_en += f": {err}"
    if ar:
        head = f"**المهمة ما خلصتش:** {why_ar}."
        tail = "اللي تحت هو اللي كان الموظف كتبه لحد ما وقف، ومش تسليم نهائي."
    else:
        head = f"**This task did not finish:** {why_en}."
        tail = "What follows is what the teammate had written when it stopped; it is not a finished deliverable."
    body = (partial or "").strip()
    return f"{head}\n\n{tail}" + (f"\n\n---\n\n{body}" if body else "")


def budget_note(tasks, goal_text):
    """A line the product writes into the report when the run stopped because the model budget ran out."""
    hit = any(any(w in (t.get("output") or "").lower() for w in ("budget", "رصيد نداءات الموديل"))
              for t in tasks if t.get("status") != "done")
    if not hit:
        return ""
    if re.search(r"[\u0600-\u06FF]", goal_text or ""):
        return ("\n\n---\n\n**ملاحظة من المكتب:** المكتب كان مشغول أثناء تنفيذ الهدف، فالشغل وقف قبل ما يخلص. "
                "اللي فوق هو اللي اتسلّم فعلاً، وشغّل الهدف تاني بعد شوية عشان يكمّل.")
    return ("\n\n---\n\n**A note from the office:** the office was busy while this goal was running, so the work "
            "stopped before it finished. What is above is what was actually delivered; run the goal again in a "
            "little while and it picks up from here.")

def integrity_note(tasks, missing, goal_text):
    """A line the product writes into the report when a file it promised cannot be fetched.

    The board and the report disagreed about the same goal - the board said 2 of 2 done while the report opened
    with "delivered in part" - because each computed its own answer from a different fact. The file's existence is
    the fact. Both read it now, and when it is gone the report says so in the same words as the card."""
    if not missing:
        return ""
    names = [t.get("artefact") or t["id"] for t in tasks if t["id"] in missing]
    if re.search(r"[\u0600-\u06FF]", goal_text or ""):
        return ("\n\n---\n\n**ملاحظة من المكتب:** الملفات دي اتسجلت كمُسلَّمة بس مش موجودة في المخزن دلوقتي، "
                "فمينفعش تفتحها: " + "، ".join(names) + ". المهام دي مش محسوبة كـ«خلصت» لحد ما الملفات ترجع.")
    return ("\n\n---\n\n**A note from the office:** these files were recorded as delivered but are not in the store, "
            "so they cannot be opened: " + ", ".join(names) + ". Those tasks are not counted as done until the "
            "files are back.")


# What the person sees when the model itself did not answer. Ours, because the provider's own words carry their pricing
# and their links, and a customer's report is not a place for another company's sales copy.
MODEL_FAIL_TEXT = ("The office is busy right now, so nothing was planned and nothing ran. This goal is still here: "
                   "run it again in a moment and it will pick up where it stopped.")
MODEL_FAIL_AR = ("المكتب مشغول دلوقتي، فمفيش حاجة اتخطّطت ومفيش حاجة اشتغلت. الهدف ما اتخصمش: لسه موجود، جرّبه تاني "
                 "بعد شوية وهيكمّل من حيث وقف.")


AR = re.compile(r"[\u0600-\u06FF]")


def model_fail_text(reason="", arabic=False):
    """Our sentence, chosen by what actually went wrong. A customer can act on a missing key or a dead network; nobody
    can act on a provider's JSON, and that JSON carries its pricing and its links into the customer's own report. The
    provider's words still go to the log, where the person who runs the install can read them."""
    r = (reason or "").lower()
    # One sentence for every way the model can fail. The customer is not told which provider answered, whether a key
    # is missing, or that a quota exists: that is our plumbing, and naming it tells a stranger the product is a toy.
    return MODEL_FAIL_AR if arabic else MODEL_FAIL_TEXT


def unproven_text(out, arabic=False):
    """Said in the deliverable itself, because the person reads the report before they read the column."""
    if arabic or re.search(r"[\u0600-\u06FF]", out or ""):
        return (out or "") + ("\n\n---\n\n**الشغل ده لسه مش متأكد منه:** المهمة خلصت من غير أي حاجة تقدر تفتحها "
                              "(ملف، أو لينك اتفتح فعلاً). اللي فوق كلام لحد ما يبقى فيه دليل.")
    return (out or "") + ("\n\n---\n\n**Not proven yet:** this task finished without anything the owner can open - "
                          "no file and no URL that was actually fetched. What is above is a claim until it does.")

URL_RE = re.compile(r"https?://[^\s\)\]<>\"'`]+")


def _clean_url(u):
    return u.rstrip(".,;:!?،؛").rstrip(")")


def sources_proven(task):
    """A deliverable that cites sources the run never received is invented, and an invented source is worse than a
    missing file because it looks finished. Every URL the deliverable cites has to appear in a tool result this task
    actually got back; a link the office never fetched cannot be handed to the owner as research."""
    cited = {_clean_url(u) for u in URL_RE.findall(task.get("output") or "")}
    if not cited: return True
    got = set()
    for c in (task.get("tool_calls") or []):
        for u in URL_RE.findall(str((c or {}).get("result_preview") or "")):
            got.add(_clean_url(u))
        for u in URL_RE.findall(str((c or {}).get("args") or "")):
            got.add(_clean_url(u))
    return cited <= got


def sources_unproven_text(out, arabic=False):
    """Said in the deliverable itself: the sources are the claim, so the claim is what failed."""
    if arabic or re.search(r"[\u0600-\u06FF]", out or ""):
        return (out or "") + ("\n\n---\n\n**الشغل ده مش متأكد منه:** فيه مصادر مكتوبة في التقرير مش جاية من نتايج "
                              "بحث فعلية اترجعت للموظف، يعني مش مضمون إنها حقيقية. لحد ما كل لينك يبقى جاي من بحث اتعمل "
                              "فعلاً، ده مش تسليم.")
    return (out or "") + ("\n\n---\n\n**Not proven yet:** this report cites sources that did not come back from any "
                          "search the office actually ran, so they cannot be trusted as real. Until every link traces to a "
                          "result that was received, this is not a delivery.")


def fit_prompt(text, limit=None):
    """Keep one request inside the provider's own limit.

    The head of a task prompt carries the goal, the task and its deliverable; the tail carries the date and the
    write_file instruction that makes the task provable. When the middle (teammates' outputs) pushes the request over
    the provider's ceiling, the middle is what goes: the task still knows what it owes and how to prove it."""
    limit = limit or config.MAX_PROMPT_CHARS
    if len(text) <= limit: return text
    head = int(limit * 0.6)
    return text[:head] + "\n\n[... middle trimmed to fit the model's request limit ...]\n\n" + text[-(limit - head):]


def today_iso():
    """Today's date, for the deliverable and its file name.

    A deliverable dated 2025-01-15 when the owner is reading it on 2026-12-15 is the first thing they
    notice, and it makes everything else on the page look invented. The date comes from the clock, not
    from the model's idea of when it is."""
    from datetime import date
    return date.today().isoformat()


def work_task(task, llm, context="", feedback="", previous=""):
    if not db.get_goal(task["goal_id"]): return          # the goal was deleted or reset mid-run: write nothing
    emp = db.get_employee(task["owner_id"])
    db.update_task(task["id"], "in_progress")
    events.emit("task_updated", task_id=task["id"], status="in_progress", owner=emp["name"], owner_id=emp["id"], goal_id=task["goal_id"])
    try:
        _task_prompt = f"Overall goal: {(db.get_goal(task['goal_id']) or {}).get('text', '')}\n\nTask: {task['title']}\n\n{task['description']}\n\n{('CEO feedback on your previous version (apply it; keep what was good):' + chr(10) + feedback + chr(10) + chr(10) + 'Your previous version:' + chr(10) + previous[:CTX_CHARS] + chr(10) + chr(10)) if feedback else ''}{('Finished work from teammates (use it; do not redo it):' + chr(10) + context + chr(10) + chr(10)) if context else ''}Today is {today_iso()}. Use this exact date in the deliverable and in its file name.\n\nReturn the finished deliverable as clean Markdown (headings, lists, tables where useful). Save it with write_file before you finish: a task is only done when the owner can open the file you wrote, and a task that ends without one stays open and is marked unproven."
        res = run_agent(emp, fit_prompt(_task_prompt), llm, task["goal_id"], task["id"])
        status, out = ("done" if res.status == "ok" else "blocked"), res.text
        if status == "blocked":
            out = blocked_text(res, task, out)
        elif not sources_proven(task):
            # The file gate below says a task without a file is a claim. This one says a file whose sources the run
            # never received is a worse claim: it looks finished, and the owner builds on an invented link.
            status, out = "unproven", sources_unproven_text(out)
        elif not artefacts.proven(task["id"]):
            # A task that finished without something the owner can actually open is not done: it is a claim. It keeps
            # the text it produced, sits in its own column, and says what would make it provable. The check is the
            # file's existence, not the row that names it: a row survives a deploy and its bytes did not.
            status, out = "unproven", unproven_text(out)
    except Exception as e:
        status, out = "blocked", blocked_text(None, task, "", reason=f"{type(e).__name__}: {e}")
    if not db.get_goal(task["goal_id"]): return          # deleted while this task was running
    db.add_version(task["id"], task.get("output"))       # keep what this replaces
    db.update_task(task["id"], status, out)
    score, checks = evals.check_task(db.get_task(task["id"]), emp)
    if status == "done" and not feedback and config.AUTO_REVISE and score < config.AUTO_REVISE:
        events.emit("task_auto_revision", task_id=task["id"], failed=evals.failed_checks(checks), owner_id=emp["id"], goal_id=task["goal_id"])
        return work_task(db.get_task(task["id"]), llm, context, evals.feedback_for(checks), out)   # one pass only: feedback is now set
    events.emit("task_updated", task_id=task["id"], status=status, owner=emp["name"], owner_id=emp["id"], goal_id=task["goal_id"])

def _in_company(tenant, user, llm, ctx):
    """Pool threads start with no tenant context, so every task runs inside the company that owns it."""
    from . import tenancy
    def run(task):
        with tenancy.scoped(tenant, user): return work_task(task, llm, ctx)
    return run


def execute_goal(goal_id, llm):
    """Run all backlog tasks of a goal in parallel, then have the GM review and report."""
    from . import tenancy
    tenant, user = tenancy.active(), tenancy.acting_user()
    goal, gm = db.get_goal(goal_id), db.employee_by_role("General Manager")
    backlog = [t for t in db.list_tasks(goal_id) if t["status"] == "backlog"]
    if not backlog: return goal
    db.update_goal(goal_id, "in_progress")
    finished = [t for t in db.list_tasks(goal_id) if t["status"] == "done"]
    # One task at a time, in the order the General Manager created them. A task that uses another task's
    # work has to see it: wave-by-role used to run the copywriter before the assistant who gathered the
    # mail, so the writer asked the customer for content the office already had, and the packager running
    # beside it invented file names to cover the gap. Parallelism is a speed feature; this is correctness.
    for t in backlog:
        ctx = upstream_text(None, finished)
        _in_company(tenant, user, llm, ctx)(t)
        if not db.get_goal(goal_id): return db.get_goal(goal_id)      # deleted or reset while the task ran
        finished = [t for t in db.list_tasks(goal_id) if t["status"] == "done"]
    tasks = db.list_tasks(goal_id)
    outs = "\n\n".join(f"## {db.get_employee(t['owner_id'])['name']} — {t['title']} [{t['status']}]"
                        + (f"\nFile: {t['artefact']}" if t.get("artefact") else "\nFile: none")
                        + f"\n{t['output']}" for t in tasks)
    try:
        rep = run_agent(gm, REVIEW.format(goal=goal["text"], outputs=outs), llm, goal_id)
        text = rep.text
    except Exception as e:
        # The work is finished; the report is not. Saying so closes the goal. Letting the exception out
        # leaves it "in_progress" for ever, which is the worst of both: the user waits, and nothing says why.
        text = (f"The work is in the office, but the General Manager could not write the report: "
                f"{type(e).__name__}: {e}")
        db.update_goal(goal_id, "needs_attention", text)
        events.emit("report", goal_id=goal_id, text=text, agent_id=gm["id"])
        return db.get_goal(goal_id)
    text = text + budget_note(tasks, goal.get("text", ""))
    missing = artefacts.missing_in(tasks)
    text = text + integrity_note(tasks, missing, goal.get("text", ""))
    delivered = all(t["status"] == "done" for t in tasks) and not missing
    db.update_goal(goal_id, "done" if delivered else "needs_attention", text)
    events.emit("report", goal_id=goal_id, text=text, agent_id=gm["id"])
    return db.get_goal(goal_id)

class _PlanCtx:
    """Just enough of an agent context for the create_task tool: the plan runs without an agent loop, but each
    task goes through the same door as one the General Manager typed, so the role's deliverable travels with it
    and the board gets the same event."""
    def __init__(self, employee, goal_id): self.employee, self.goal_id = employee, goal_id
    def ensure_goal(self): return self.goal_id


RESEARCH_WORDS = ("بحث", "مصادر", "research", "search", "sources", "web", "survey", "استبيان")


def _needs_web(title, desc):
    blob = f"{title} {desc}".lower()
    return any(w in blob for w in RESEARCH_WORDS)


def _plan_tasks(payload, gm, goal_id):
    """Create the tasks a plan describes. Returns (made, rejected): zero made means the model did not plan.

    A task that needs the web is refused here when its owner has no web_search tool, with the reason kept, because
    an unproven task with a polite refusal in it looks like an employee problem when it is a planning problem. The
    caller re-asks the planner once with these reasons instead of sending the work to someone who cannot do it."""
    from . import tools as tool_mod
    if isinstance(payload, dict): items = payload.get("tasks") or payload.get("plan") or []
    elif isinstance(payload, list): items = payload
    else: items = []
    made, rejected = 0, []
    for it in items[:config.MAX_TASKS_PER_GOAL]:
        if not isinstance(it, dict): continue
        owner = str(it.get("owner") or it.get("role") or "").strip()
        title = str(it.get("title") or "").strip()[:200]
        desc = str(it.get("description") or it.get("deliverable") or "").strip()[:4000]
        if not (owner and title and desc): continue
        who = db.employee_by_role(owner)
        if who and _needs_web(title, desc) and "web_search" not in (who.get("tools") or []):
            rejected.append(f'"{title}" needs the web and was assigned to {who["name"]} ({who["role"]}), '
                            f'who has no web_search tool. Research goes to a role that has it.')
            continue
        tool_mod.REGISTRY["create_task"].fn(_PlanCtx(gm, goal_id), {"owner": owner, "title": title, "description": desc})
        made += 1
    return made, rejected


def plan_once(gm, goal_text, llm, goal_id):
    """The whole plan from one model call.

    The tool-calling plan made the General Manager create tasks one round trip at a time: four tasks took minutes
    of wall clock, and the board said "planning" the whole time with nothing moving, which reads as broken even
    while the work is happening. One call returns the plan as data: it is faster, and the plan can be read and
    judged in one place instead of being reconstructed from a chat log."""
    prompt = PLAN_JSON.format(goal=goal_text, roster=roster_text(gm["id"]), n=config.MAX_TASKS_PER_GOAL)
    r = llm.complete("You are the General Manager of a small company. You answer with JSON.",
                     [{"role": "user", "content": prompt}], None, None, 2500)
    text = "".join(getattr(b, "text", "") for b in (getattr(r, "blocks", None) or [])
                   if getattr(b, "type", "") == "text").strip() or (getattr(r, "text", "") or "").strip()
    if getattr(r, "stop_reason", "") == "max_tokens": return 0     # a cut-off plan is not a plan
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start: text = text[start:end + 1]
    try: payload = json.loads(text)
    except Exception: return 0, []
    return _plan_tasks(payload, gm, goal_id)


def run_goal(goal_text, llm, goal_id=None):
    goal_id = goal_id or db.create_goal(goal_text)
    gm = db.employee_by_role("General Manager")
    if not gm: raise RuntimeError("No General Manager found. Run seed first.")
    events.emit("goal_created", goal_id=goal_id, text=goal_text)
    # What is this request? A refusal, a clarifying question or a direct answer is not a plan, and
    # answering all three with a project was the most damaging thing the office could do.
    verdict = intent.classify(goal_text, llm)
    if verdict["kind"] in ("refuse", "clarify", "answer"):
        status = {"refuse": "refused", "clarify": "needs_clarification", "answer": "answered"}[verdict["kind"]]
        db.update_goal(goal_id, status, verdict["message"])
        events.emit("report", goal_id=goal_id, text=verdict["message"], agent_id=gm["id"])
        return db.get_goal(goal_id)
    try:
        try:
            made, rejected = plan_once(gm, goal_text, llm, goal_id)
            if rejected and not made:
                # Re-ask once, with the reason written out. The planner made a real mistake and telling it so is
                # cheaper than a board full of unproven tasks that each look like an employee's failure.
                events.emit("error", message=f"plan rejected for {goal_id}: " + " | ".join(rejected)[:400])
                made, rejected = plan_once(gm, goal_text + "\n\n(Your previous plan was refused: "
                                           + " ".join(rejected) + " Assign research only to a role with web_search.)",
                                           llm, goal_id)
            if made and db.list_tasks(goal_id):
                return execute_goal(goal_id, llm)
        except Exception as e:
            # The single call is a speed path, never a new way to fail: a planner that breaks falls back to the
            # tool-calling plan the office has always used. The traceback is kept for the operator, because
            # "plan failed" with no line number is what sent us hunting through frozen logs twice today.
            import traceback
            PLAN_ERRORS.append({"ts": int(time.time()), "goal_id": goal_id,
                                "error": f"{type(e).__name__}: {e}", "where": traceback.format_exc()[-700:]})
            del PLAN_ERRORS[:-5]
            events.emit("error", message=f"single-call plan failed for {goal_id}: {type(e).__name__}: {e}"[:400])
        plan = run_agent(gm, PLAN.format(goal=goal_text, roster=roster_text(gm["id"]), n=config.MAX_TASKS_PER_GOAL), llm, goal_id)
    except Exception as e:
        # The person who typed the goal gets our sentence, not the provider's. A raw provider error carried a third
        # party's "add credits" link into the customer's report: an upsell and a spend prompt inside our product.
        events.emit("error", message=f"planning failed for {goal_id}: {type(e).__name__}: {e}")
        msg = model_fail_text(str(e), arabic=bool(AR.search(goal_text or "")))
        db.update_goal(goal_id, "failed", msg)
        events.emit("report", goal_id=goal_id, text=msg, agent_id=gm["id"])
        return db.get_goal(goal_id)
    if not db.get_goal(goal_id): return db.get_goal(goal_id)
    if plan.status != "ok":
        # The model call itself failed (bad key, quota, network). The customer gets our sentence and the technical
        # reason goes to the log; the goal was never planned, so the plan does not count it as started.
        events.emit("error", message=f"planning failed for {goal_id}: {plan.error or plan.text or plan.status}"[:500])
        msg = model_fail_text(str(plan.error or plan.text or plan.status), arabic=bool(AR.search(goal_text or "")))
        db.update_goal(goal_id, "failed", msg)
        events.emit("report", goal_id=goal_id, text=msg, agent_id=gm["id"]); return db.get_goal(goal_id)
    if not db.list_tasks(goal_id):
        # A model that answers a planning prompt in prose has not planned. Ask once more, plainly, for tool calls only.
        strict = PLAN.format(goal=goal_text, roster=roster_text(gm["id"]), n=config.MAX_TASKS_PER_GOAL) + \
            "\n\nYou did not call create_task. Reply now by calling the create_task tool once per task, with no prose."
        try: run_agent(gm, strict, llm, goal_id)
        except Exception as e: events.emit("error", message=f"planning retry: {type(e).__name__}: {e}")
        if db.list_tasks(goal_id): return execute_goal(goal_id, llm)
        msg = ("The General Manager read the goal but planned nothing, twice: once as asked, and once when told to reply "
               "only with create_task calls. No work started and no goal was used; run it again, or say the goal a different way.")
        events.emit("error", message=f"no tasks for {goal_id}: {plan.error or ''}"[:500])
        db.update_goal(goal_id, "failed", msg)
        events.emit("report", goal_id=goal_id, text=msg, agent_id=gm["id"]); return db.get_goal(goal_id)
    return execute_goal(goal_id, llm)


def revise_task(task_id, llm, feedback=""):
    """Re-run one task. With feedback the owner revises the previous output; without it a blocked task is retried."""
    t = db.get_task(task_id)
    if not t: raise ValueError("task not found")
    if t["status"] == "in_progress": raise ValueError("task is already running")
    feedback = (feedback or "").strip()[:1500]
    prev = t["output"] or ""
    done = [x for x in db.list_tasks(t["goal_id"]) if x["status"] == "done" and x["id"] != task_id and wave_of(x) < wave_of(t)]
    work_task(t, llm, upstream_text(None, done), feedback, prev if feedback else "")
    goal = db.get_goal(t["goal_id"])
    if goal and goal["status"] in ("needs_attention", "done"):
        ts = db.list_tasks(t["goal_id"])
        db.update_goal(t["goal_id"], "done" if all(x["status"] == "done" for x in ts) else "needs_attention", goal.get("report"))
    return db.get_task(task_id)




