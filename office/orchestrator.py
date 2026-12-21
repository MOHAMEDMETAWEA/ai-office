"""Goal lifecycle: GM plans -> owners execute in waves (research, makers, reviewers; parallel inside a wave) -> GM reviews and reports to the CEO."""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from . import artefacts, config, db, evals, events, intent, tenancy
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
# How much of a teammate's finished work a later task is handed inline. It used to be 3500 characters per
# teammate, which a three-task goal turned into ten thousand characters resent on every call of every step: the
# single largest thing in the request after the conversation itself. The head already tells the model the file's
# name and that read_file opens it, so the inline copy only has to be enough to know what the teammate decided.
CTX_CHARS = 1200
PLAN_ERRORS = []          # the last few single-call planning failures, with where they happened

def wave_of(task):
    role = (db.get_employee(task["owner_id"]) or {}).get("role")
    for i, w in enumerate(WAVES):
        if w and role in w: return i
    return 1

def upstream_text(task, done_tasks):
    """What the next task starts with: the earlier teammates' finished files, not only their chat messages.

    The file is the deliverable, so the task that has to convert, review or extend it needs the file itself.
    Before this only `output` crossed the gap, so a task told to turn "the study" into Word had never seen it.
    """
    parts = []
    for t in done_tasks:
        if t["status"] != "done": continue
        who = (db.get_employee(t["owner_id"]) or {}).get("name", "teammate")
        art = t.get("artefact")
        body = (t.get("output") or "").strip()
        if art:
            data, _ctype = artefacts.read(t["id"], art)
            if data:
                text = data.decode("utf-8", "replace").strip()
                if text: body = text          # the file wins over the chat message about the file
        if not body: continue
        head = f"### {who} - {t['title']}" + (f'\nFile: {art} - open it with read_file("{art}")' if art else "")
        parts.append(f"{head}\n{body[:CTX_CHARS]}")
    return "\n\n".join(parts)


# The phrases blocked_text writes, and the only ones budget_note looks for: the report note and the card have to
# agree on why a task stopped, or the report says "the office was busy" over a task that hit its own call ceiling.
BUSY_PHRASES = ("المزوّد مشغول", "provider was busy")
CEILING_PHRASES = ("سقف المهمة", "call ceiling")


def _short(task, limit=60):
    """The task's own name, short enough to sit inside a sentence about it."""
    t = " ".join(str((task or {}).get("title") or "this task").split())
    return t if len(t) <= limit else t[:limit - 1].rstrip() + "\u2026"


def blocked_text(res, task, partial, reason=None):
    """Why this task stopped, in the product's own words, ahead of whatever the teammate had written.

    Three different things used to collapse into one sentence. A provider busy for a minute, a provider that
    refused for the day, and this office's own per-run call ceiling all read "your model budget ran out" - so a
    customer with 1900 of their 2000 calls left was told their quota was gone. The cause is now read from the run's
    own evidence, in the order that matters, and every message ends with what the person can do next: a reason
    they cannot act on is still a wall.
    """
    goal_text = (db.get_goal(task.get("goal_id")) or {}).get("text", "")
    ar = bool(re.search(r"[\u0600-\u06FF]", goal_text or ""))
    status = getattr(res, "status", None)
    err = str(reason or (getattr(res, "error", None) if res is not None else "") or "")
    low = err.lower()
    if "402" in low or "insufficient" in low or "per day" in low or "per-day" in low or "daily" in low:
        cause = "day"
    elif "429" in low or "rate limit" in low or "rate_limit" in low or "too many requests" in low:
        cause = "busy"
    elif "413" in low or "too large" in low or "context length" in low or "maximum context" in low:
        cause = "too_big"
    elif status == "budget_exceeded":
        cause = "ceiling"
    elif status == "max_steps":
        cause = "steps"
    else:
        cause = "error"

    if ar:
        head, action = {
            "day": ("**المهمة ما خلصتش:** مزوّد الموديل رفض النهاردة — دي حصته اليومية، مش حصتك إنت.",
                    "اللي تعمله: جرّب الهدف تاني بكرة. حسابك عندنا ما اتخصمش، والهدف محفوظ زي ما هو."),
            "busy": ("**المهمة ما خلصتش:** مزوّد الموديل كان مشغول دلوقتي، مش إن رصيدك خلص.",
                     "اللي تعمله: جرّب الهدف تاني بعد دقيقتين — بيكمّل من حيث وقف."),
            "too_big": ("**المهمة ما خلصتش:** الطلب كبر على الموديل في خطوة واحدة.",
                        "اللي تعمله: جرّب تاني، ولو اتكرر قسّم الهدف لجزئين أصغر."),
            "ceiling": (f"**المهمة ما خلصتش:** المهمة الواحدة احتاجت أكتر من سقف النداءات المسموح عندنا ({config.MAX_STEPS} خطوة).",
                        f"اللي خلص من الشغل تحت، والناقص إن «{_short(task)}» ماوصلتش للتسليم الكامل. "
                        "اللي تعمله: جرّب تاني، ولو اتكرر قسّم الهدف لمهمتين أصغر."),
            "steps": (f"**المهمة ما خلصتش:** الموظف استهلك كل خطواته المسموحة ({config.MAX_STEPS} خطوة) قبل ما يخلّص المهمة.",
                      f"اللي خلص منها تحت، والناقص إن «{_short(task)}» لسه محتاجة تتمة. "
                      "اللي تعمله: جرّب تاني، أو قسّم المهمة لخطوتين."),
            "error": ("**المهمة ما خلصتش:** النداء للموديل فشل." + (f": {err}" if err else ""),
                      "اللي تعمله: جرّب تاني بعد شوية؛ لو اتكرر ابعتلنا السطر اللي فوق."),
        }[cause]
        tail = "اللي تحت هو اللي كان الموظف كتبه لحد ما وقف، ومش تسليم نهائي."
    else:
        head, action = {
            "day": ("**This task did not finish:** the model provider refused for the day. That is the provider's "
                    "daily allowance, not yours.",
                    "What you can do: run the goal again tomorrow. Nothing was taken off your plan, and the goal is "
                    "saved as it is."),
            "busy": ("**This task did not finish:** the model provider was busy just now. Your own allowance is not "
                     "used up.",
                     "What you can do: run the goal again in a couple of minutes; it continues from where it stopped."),
            "too_big": ("**This task did not finish:** the request was too large for the model in one step.",
                        "What you can do: run it again, and if it repeats, split the goal into two smaller ones."),
            "ceiling": (f"**This task did not finish:** one task needed more model calls than this office allows in "
                        f"a single run ({config.MAX_STEPS} steps).",
                        f"Below is the work that was done; what is missing is the rest of \u201c{_short(task)}\u201d. "
                        "What you can do: run it again, and if it repeats, split the goal so each task finishes "
                        "inside its ceiling."),
            "steps": (f"**This task did not finish:** the teammate used all of its allowed steps "
                      f"({config.MAX_STEPS}) without finishing.",
                      f"Below is what it produced; what is missing is the rest of \u201c{_short(task)}\u201d. "
                      "What you can do: run it again, or split the task in two."),
            "error": ("**This task did not finish:** the model call failed." + (f": {err}" if err else ""),
                      "What you can do: run it again in a moment; if it repeats, send us the line above."),
        }[cause]
        tail = "What follows is what the teammate had written when it stopped; it is not a finished deliverable."
    body = (partial or "").strip()
    return f"{head}\n\n{action}\n\n{tail}" + (f"\n\n---\n\n{body}" if body else "")


def budget_note(tasks, goal_text):
    """A line the product writes into the report when the run stopped before finishing, in the same words as the card."""
    stopped = " ".join((t.get("output") or "") for t in tasks if t.get("status") != "done")
    busy = any(p in stopped for p in BUSY_PHRASES)
    ceiling = any(p in stopped for p in CEILING_PHRASES)
    if not (busy or ceiling):
        return ""
    ar = bool(re.search(r"[\u0600-\u06FF]", goal_text or ""))
    if ar:
        why = ("المكتب كان مشغول أثناء تنفيذ الهدف" if busy else
               "سقف نداءات المهمة الواحدة وقف مهمة من المهام")
        return ("\n\n---\n\n**ملاحظة من المكتب:** " + why + "، فالشغل وقف قبل ما يخلص. "
                "اللي فوق هو اللي اتسلّم فعلاً، وشغّل الهدف تاني عشان يكمّل.")
    why = ("the office was busy while this goal was running" if busy else
           "one task needed more calls than a single run allows")
    return ("\n\n---\n\n**A note from the office:** " + why + ", so the work stopped before it finished. "
            "What is above is what was actually delivered; run the goal again and it picks up from here.")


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
MODEL_FAIL_TEXT = ("The model did not answer, so nothing was planned and nothing ran. This goal is still here and "
                   "nothing was charged: start it again and it plans from the start. Tasks it already created stay.")
MODEL_FAIL_AR = ("الموديل ما ردّش، فمفيش حاجة اتخطّطت ومفيش حاجة اشتغلت. الهدف ما اتخصمش ولسه موجود: ابدأه تاني "
                 "وهيتخطّط من الأول، وأي مهام اتعملت قبل كده بتفضل مكانها.")


AR = re.compile(r"[\u0600-\u06FF]")

# A provider busy for a minute is not a key that is missing: one fixes itself and the person should not have to come
# back for it. The goal goes into the queue the product already has, and the page says what is actually true.
TRANSIENT_FAIL = ("429", "rate limit", "rate_limit", "too many requests", "timeout", "timed out", "timedout",
                  "connection", "temporarily", "overloaded", "503", "502", "504", "busy")
# Out for the day is a different sentence from busy for a minute: one is back shortly, the other is back at reset.
DAY_FAIL = ("402", "insufficient", "per day", "per-day", "daily", "quota")
# The first wait after a busy refusal, doubled on each further refusal and capped at an hour. Short enough
# that a provider that comes back in ten minutes is used, long enough that a counter which has not moved is
# not re-asked every five minutes.
RETRY_BACKOFF = 15 * 60


def _queued_before(goal_id):
    try:
        return bool(db.q1("SELECT v FROM meta WHERE k=?", (f"queued_once:{goal_id}",)))
    except Exception:
        return False


def goal_resume_at(goal_id):
    """When the queue may try this goal again, as an epoch second. 0 means "now".

    A goal that parked because every provider refused must come back on its own, and it must come back at a time
    that can actually work: the refusal is a counter that moves at a reset, so retrying in five minutes is the same
    refusal with a fresh timestamp."""
    try:
        row = db.q1("SELECT v FROM meta WHERE k=?", (f"resume_goal:{goal_id}",)) or {}
        return float(row.get("v") or 0)
    except Exception:
        return 0


def _goal_tries(goal_id):
    try:
        row = db.q1("SELECT v FROM meta WHERE k=?", (f"goal_tries:{goal_id}",)) or {}
        return int(row.get("v") or 0)
    except Exception:
        return 0


def plan_failed(goal_id, gm, reason, goal_text):
    """The goal could not be planned: queue it when the office was merely busy, fail it when it truly failed.

    This used to queue exactly once and then fail on the second refusal, which turned a provider's daily counter
    into a dead goal: five of ten goals on 18 Dec died that way, all at the first step, none of them the customer's
    fault. A refusal that is a counter is a wait, not a verdict - so the goal stays queued, the sentence names the
    time it will try again, and the drain respects that time instead of spending the next five minutes re-asking a
    provider that has already said no for the day."""
    ar = bool(AR.search(goal_text or ""))
    low = str(reason or "").lower()
    day = any(t in low for t in DAY_FAIL)
    if day or any(t in low for t in TRANSIENT_FAIL):
        tries = _goal_tries(goal_id)
        at = _resume_at() if day else time.time() + min(RETRY_BACKOFF * (2 ** min(tries, 5)), 3600)
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
        if day:
            msg = (f"المزوّد مش متاح لليوم، فمفيش حاجة اتخطّطت لسه. الهدف محفوظ في الطابور وهيرجع لوحده حوالي **{when}**، "
                   "ومش محتاج تعمله حاجة، ومفيش حاجة اتخصمت." if ar else
                   "The model provider is out for today, so nothing has been planned yet. This goal is saved in the "
                   f"queue and starts by itself around **{when}**; there is nothing for you to do, and nothing was charged.")
        else:
            msg = (f"المكتب مشغول دلوقتي، فمفيش حاجة اتخطّطت لسه. الهدف محفوظ في الطابور وهيرجع لوحده حوالي **{when}**، "
                   "ومش محتاج تعمله حاجة، ومفيش حاجة اتخصمت." if ar else
                   "The office is busy right now, so nothing has been planned yet. This goal is saved in the queue and "
                   f"starts by itself around **{when}**; there is nothing for you to do, and nothing was charged.")
        db.update_goal(goal_id, "queued", msg)
        try:
            db.meta_put(f"queued_once:{goal_id}", "1")
            db.meta_put(f"resume_goal:{goal_id}", str(at))
            db.meta_put(f"goal_tries:{goal_id}", str(tries + 1))
        except Exception:
            pass
        events.emit("goal_queued", goal_id=goal_id, text=goal_text, why="the office was busy", resume_at=int(at))
    else:
        msg = model_fail_text(str(reason or ""), arabic=ar)
        db.update_goal(goal_id, "failed", msg)
    events.emit("report", goal_id=goal_id, text=msg, agent_id=gm["id"])
    return db.get_goal(goal_id)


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


_FACTS_READY = False


def _facts_ready():
    """The shared memory table, created once per process. A read path must never fail because it could not migrate."""
    global _FACTS_READY
    if _FACTS_READY: return
    try:
        db.x("CREATE TABLE IF NOT EXISTS goal_facts(goal_id TEXT, kind TEXT, key TEXT, value TEXT, "
             "by_employee TEXT, ts REAL)")
    except Exception:
        pass
    _FACTS_READY = True


def remember(goal_id, kind, key, value, by_employee=""):
    """One row of what the office knows about this goal: the client's ask, a decision, a failed attempt, a file.

    `failed_attempt` is written with the same care as a success: a system that only remembers what worked relearns
    the same mistake every day."""
    if not goal_id: return
    _facts_ready()
    try:
        db.x("INSERT INTO goal_facts(goal_id, kind, key, value, by_employee, ts) VALUES(?,?,?,?,?,?)",
             (goal_id, kind, str(key or "")[:120], str(value or "")[:800], str(by_employee or "")[:60], time.time()))
    except Exception:
        pass


def facts_digest(goal_id, limit=6):
    """What every teammate needs from the ones before them, in a few hundred tokens instead of their whole reports.

    Empty when the table has nothing yet, so a goal already running falls back to the old paste and nothing breaks."""
    if not goal_id: return ""
    _facts_ready()
    try:
        rows = db.q("SELECT kind, key, value, by_employee FROM goal_facts WHERE goal_id=? ORDER BY ts", (goal_id,))
    except Exception:
        return ""
    if not rows: return ""
    files = [r for r in rows if r["kind"] == "artefact"]
    fails = [r for r in rows if r["kind"] == "failed_attempt"]
    decs = [r for r in rows if r["kind"] == "decision"]
    out = []
    if decs:
        out.append("Decisions already taken (do not reopen them):")
        out += [f"- {r['value']}" for r in decs[-limit:]]
    if files:
        out.append("Files teammates already delivered (open them instead of redoing the work):")
        out += [f"- {r['key']} by {r['by_employee'] or 'a teammate'}: {r['value']}" for r in files[-limit:]]
    if fails:
        out.append("Already tried and failed (do not repeat these):")
        out += [f"- {r['value']}" for r in fails[-limit:]]
    return "\n".join(out)


# A dropped connection is not a verdict about the work. On 19 Dec a review task reached in_progress and died on
# "network error: The read operation timed out" - the most transient failure there is - and it went straight to
# blocked, the same terminal state a refusal used to end a goal with. The customer saw a product that cannot review
# a document when in fact the provider blinked. These are the words a transient failure arrives in.
TRANSIENT = ("timed out", "timeout", "connection reset", "connection aborted", "connection error", "network error",
             "temporarily unavailable", "remote end closed", "incompleteread", "bad gateway", "service unavailable",
             "gateway timeout", "502", "503", "504")
TRANSIENT_TRIES = 3
TRANSIENT_BACKOFF = (30, 120, 300)      # seconds; the first retry is the one that usually works


def _transient(text):
    """True when the failure is a dropped connection rather than something about this task's work."""
    low = str(text or "").lower()
    return any(t in low for t in TRANSIENT)


def _transient_tries(task_id):
    try:
        return int((db.q1("SELECT v FROM meta WHERE k=?", (f"transient:{task_id}",)) or {}).get("v") or 0)
    except Exception:
        return 0


def _retry_text(task, at, tries=0):
    ar = bool(AR.search((task.get("title") or "") + " " + (task.get("description") or "")))
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
    if ar:
        return (f"الاتصال بالمزوّد انقطع في نص الشغل، فالمهمة دي هترجع لوحدها حوالي **{when}** وتكمّل من غير ما تعمل "
                "حاجة. مفيش حاجة اتخصمت.")
    return (f"The connection to the provider dropped mid-task, so this task tries again by itself around **{when}**; "
            "there is nothing for you to do, and nothing was charged.")


def _last_refusals():
    """The providers' own words for the last failed chain.

    The error that reaches this module says only "every provider in the chain refused"; the number that decides
    between a twenty-second wait and a wait until midnight lives in the router's own log of refusals. Without it a
    per-minute limit was read as a daily one and the task parked for a day.
    """
    try:
        rows = getattr(_llm_module(), "LAST_ERRORS", []) or []
        return " ".join(str(f) for f in (rows[-1].get("failures") or []))
    except Exception:
        return ""


def _chain_refused(text):
    """True when the run stopped because every provider in the chain refused, not because this task went wrong."""
    low = str(text or "").lower()
    return "every provider in the chain refused" in low or "the model is busy right now" in low


_MINUTE_LIMIT = re.compile(r"(?i)tokens? per minute|\bTPM\b|per minute|try again in (\d+(?:\.\d+)?)s")


def _resume_at(now=None, refusal=""):
    """When to try again, read from the provider's own refusal.

    A daily counter does not move for hours, so retrying in five minutes is the same refusal with a fresh timestamp:
    for that one the wait is until the next reset. A per-minute limit is the opposite - groq answers "Limit 8000,
    Used 7445, Requested 3434, please try again in 21.5s", and parking that task until midnight cost a whole day
    for a twenty-second wait. Observed on 19 Dec: the first task of a goal spent the minute's tokens, the second
    was refused, and a three-task goal that could have finished in a minute was told it would come back tomorrow.
    """
    now = now or time.time()
    m = _MINUTE_LIMIT.search(refusal or "")
    if m:
        try:
            secs = float(m.group(1)) if m.group(1) else 60.0
        except (TypeError, ValueError):
            secs = 60.0
        return now + max(45.0, min(secs + 15.0, 600.0))       # the provider's own number, with a small margin
    # The reset is the providers', not ours. OpenRouter and Groq count their free day from midnight UTC, and Google
    # from midnight Pacific (08:00 UTC). Parking at local midnight woke the tasks at 00:15 Cairo - 1h45m before the
    # first of those and nearly ten hours before Google's - so a task that "came back by itself" came back to the
    # same closed legs and burned its three retries. The wait is to the first reset that will actually open one.
    import calendar
    g = time.gmtime(now)
    reset = calendar.timegm((g.tm_year, g.tm_mon, g.tm_mday, 0, 15, 0, 0, 0, 0))
    while reset <= now:
        reset += 86400
    return reset


def _waiting_text(task, at):
    ar = bool(AR.search((task.get("title") or "") + " " + (task.get("description") or "")))
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
    if ar:
        return (f"المزوّد مش متاح دلوقتي، فالمهمة دي مستنية. هترجع لوحدها حوالي **{when}** وتكمّل من غير ما تعمل حاجة. "
                "مفيش حاجة اتخصمت.")
    return (f"The provider is not available right now, so this task is waiting. It resumes by itself around "
            f"**{when}**; there is nothing for you to do, and nothing was charged.")


def _llm_module():
    """The router, imported where it is used.

    resume_waiting() ran a thread that called get_llm() without importing it: every parked task raised NameError
    inside its thread, so "it comes back by itself" never happened and nothing in the request path ever saw it.
    A late import keeps the module graph as it is and makes the call real."""
    from . import llm as _llm
    return _llm


RESUME_PER_TICK = 2          # how many parked tasks one drain may start
WAIT_EXPIRES = 24 * 3600     # a task that waited a day is a decision, not a queue entry


def _delivered_text(task):
    """What a task says when it is done because its file exists: the file, in the owner's language."""
    name = task.get("artefact") or ""
    ar = bool(AR.search((task.get("title") or "") + " " + (task.get("description") or "")))
    if ar:
        return f"خلصت: الملف موجود ويُفتح — {name}"
    return f"Done: the file exists and opens - {name}"


def _expired_text(task, waited):
    ar = bool(AR.search((task.get("title") or "") + " " + (task.get("description") or "")))
    hours = int(waited // 3600)
    if ar:
        return (f"المهمة دي استنت {hours} ساعة لأن مزوّدي النماذج كانوا عند حدّهم، ومش هبدأها من غير ما تعرف. "
                "لو لسه محتاجها اكتب الهدف تاني لما الخدمة تفتح، وهتبدأ من أولها.")
    return (f"This task waited {hours} hours because every model provider was at its limit, and it will not start "
            f"without you knowing. If you still need it, ask for the goal again when the office is open and it will "
            f"run from the start.")


def resume_waiting(llm=None, start=None, limit=None):
    """Start the tasks that parked because the chain was out, once their resume time has come.

    The point of parking rather than blocking is that it ends by itself. A task that comes back and finds its own
    work already done stays done: only tasks still waiting are started, and a task that has an artefact is finished
    whatever its row says.

    Two limits, both learned the hard way on 19 Dec. A few tasks per drain, because a reset that wakes thirty-four
    parked tasks at once spends the whole fresh allowance before the first one produces anything, and the office is
    back to refusing goals by breakfast. And a day's expiry, because a queue that holds work for a day without
    saying so is indistinguishable from losing it."""
    started = []
    now = time.time()
    cap = int(limit or RESUME_PER_TICK)
    # Newest first. The drain used to take the oldest, so a backlog of forty-five tasks parked overnight took every
    # slot while the goal a person had just asked for sat behind them - on 20 Dec a fresh goal's two tasks waited
    # while the drain started work from the day before. The oldest tasks also expire after a day now, so serving the
    # newest first is what keeps the queue honest rather than what starves it.
    for t in db.q("SELECT * FROM tasks WHERE status='waiting' ORDER BY updated_at DESC, created_at DESC"):
        if len(started) >= cap: break
        waited_since = float(t.get("updated_at") or t.get("created_at") or 0)
        if waited_since and now - waited_since > WAIT_EXPIRES:
            db.update_task(t["id"], "blocked", _expired_text(t, now - waited_since))
            continue
        row = db.q1("SELECT v FROM meta WHERE k=?", (f"resume:{t['id']}",)) or {}
        try: at = float(row.get("v") or 0)
        except (TypeError, ValueError): at = 0
        if at and at > now: continue
        if artefacts.proven(t["id"]):
            # The work exists, so the row is done - but not with the sentence it parked with. On 20 Dec a verification
            # task came back, wrote its file, and the board showed it "done" with the text "the provider is not
            # available right now, it resumes around 01:04" still in it: a finished task that reads as a lost one.
            db.update_task(t["id"], "done", _delivered_text(t))
            # The goal's own sentence and status are derived from its tasks, so the row that just changed has to say
            # so here too. On 20 Dec the last task of a goal was finished on this path and the goal stayed
            # "needs_attention" with a report reading "2 of 3, one waiting" over three finished tasks.
            _refresh_goal_report(t["goal_id"], force=True)
            continue
        started.append(t["id"])
        # One thread per resumed task, like every other background run in the office. The tenant travels with it
        # because the resume loop runs outside any request and therefore outside any company's scope.
        tenant, user = tenancy.active(), tenancy.acting_user()
        def _run(tid=t["id"], tenant=tenant, user=user, llm=llm):
            with tenancy.scoped(tenant, user):
                task = db.get_task(tid)
                work_task(task, llm or _llm_module().get_llm())
                # The resumed task has just changed the board, and nobody else will look at this goal again: the
                # request that started it is long gone. Without this the goal kept the sentence it had while it was
                # queued - "it comes back around 00:25" - after it had already come back and run.
                _refresh_goal_report(task["goal_id"], force=True)
        threading.Thread(target=_run, daemon=True).start()
    return started


def _refresh_goal_report(goal_id, force=False):
    """Keep the goal's own sentence true after its tasks change state.

    The report was written once, when the review ran. A task that later parked again - "it comes back around 00:15" -
    left the sentence naming a moment that had already passed, while the task itself had moved to tomorrow. The board
    is the truth and the report is derived from it, so any change to a task refreshes it."""
    goal = db.get_goal(goal_id)
    # A finished goal is derived from its rows too. Leaving "done" out of the refresh made its report whichever
    # writer ran last - the reviewer's prose, or this sentence - so the same board read two different ways and the
    # customer saw the race. The reviewer's text is not lost: it stays on the general-manager task.
    if not goal or goal["status"] in ("refused", "answered", "needs_clarification"): return
    if goal["status"] == "in_progress" and not force: return
    tasks = db.list_tasks(goal_id)
    if not tasks: return
    ar = bool(AR.search(goal.get("text") or ""))
    waiting = [t for t in tasks if t["status"] == "waiting"]
    status = "queued" if waiting and len(waiting) == len(tasks) else (
        "done" if all(t["status"] == "done" for t in tasks) else "needs_attention")
    db.update_goal(goal_id, status, board_report(goal_id, tasks, arabic=ar))


def work_task(task, llm, context="", feedback="", previous=""):
    if not db.get_goal(task["goal_id"]): return          # the goal was deleted or reset mid-run: write nothing
    emp = db.get_employee(task["owner_id"])
    db.update_task(task["id"], "in_progress")
    events.emit("task_updated", task_id=task["id"], status="in_progress", owner=emp["name"], owner_id=emp["id"], goal_id=task["goal_id"])
    raw_err = ""
    err_transient = False
    try:
        _task_prompt = f"Overall goal: {(db.get_goal(task['goal_id']) or {}).get('text', '')}\n\nTask: {task['title']}\n\n{task['description']}\n\n{('CEO feedback on your previous version (apply it; keep what was good):' + chr(10) + feedback + chr(10) + chr(10) + 'Your previous version:' + chr(10) + previous[:CTX_CHARS] + chr(10) + chr(10)) if feedback else ''}{('Finished work from teammates (use it; do not redo it):' + chr(10) + context + chr(10) + chr(10)) if context else ''}Today is {today_iso()}. Use this exact date in the deliverable and in its file name.\n\nReturn the finished deliverable as clean Markdown (headings, lists, tables where useful). Save it with write_file before you finish: a task is only done when the owner can open the file you wrote, and a task that ends without one stays open and is marked unproven. write_file builds the real file for you: give it the text and a name ending in .docx and it produces a genuine Word document (Arabic reads right to left); you never have to produce binary data yourself, and saying you cannot create a .docx is wrong - the tool does it."
        res = run_agent(emp, fit_prompt(_task_prompt), llm, task["goal_id"], task["id"])
        raw_err = str(getattr(res, "error", "") or "")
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
        err_transient = bool(getattr(e, "transient", False))
        status, out = "blocked", blocked_text(None, task, "", reason=f"{type(e).__name__}: {e}")
    if status == "blocked" and _chain_refused(out):
        # The whole chain said no. That is not this task's failure and it is not a thing to tell the customer to
        # fix: the task parks with the time it will try again, and the office resumes it without anyone clicking.
        # What it parks on is read from the failure itself. A provider that failed to answer (503, a read that timed
        # out) recovers in seconds; only a chain whose legs are all closed for their own day waits for the reset.
        # On 19 Dec a gemini 503 parked two tasks until 00:15 because the other legs' day closures were in the same
        # sentence - the customer saw a lost task, not a busy minute.
        transient = err_transient or _transient((raw_err or "") + " " + _last_refusals())
        if transient:
            tries = _transient_tries(task["id"]) + 1
            if tries <= TRANSIENT_TRIES:
                status = "waiting"
                db.meta_put(f"transient:{task['id']}", str(tries))
                at = time.time() + TRANSIENT_BACKOFF[min(tries, len(TRANSIENT_BACKOFF)) - 1]
                db.meta_put(f"resume:{task['id']}", str(int(at)))
                out = _retry_text(task, at, tries)
            else:
                # It has had its three quick attempts. A fourth promise would be a task parked until midnight on a
                # failure the customer can see, so this one stops as a failure and says what it was.
                status = "blocked"
        else:
            status = "waiting"
            # A park time has to match the reason. If every leg is closed for its own day, the wait is the reset. If a
            # leg is merely rate limited - the chain is alive, just busy - the wait is minutes: on 19 Dec a Google
            # 429 that named no retry window sent three tasks to 00:15 while both Gemini legs were open and only
            # cooling down, and the customer read "it comes back tomorrow" for a five-minute pause.
            try:
                day_closed = not _llm_module().open_legs(tools=True)
            except Exception:
                day_closed = True
            at = (_resume_at(refusal=(raw_err or out) + " " + _last_refusals()) if day_closed
                  else time.time() + 300)
            db.meta_put(f"resume:{task['id']}", str(int(at)))
            out = _waiting_text(task, at)
    if status == "blocked" and _transient(raw_err or out):
        # Same rule as a refusal, one layer down: a dropped connection gets a short backoff and a stored attempt
        # count, and only an exhausted count blocks. Without the count a task would retry a dead route for ever.
        tries = _transient_tries(task["id"]) + 1
        db.meta_put(f"transient:{task['id']}", str(tries))
        if tries <= TRANSIENT_TRIES:
            status = "waiting"
            at = time.time() + TRANSIENT_BACKOFF[min(tries, len(TRANSIENT_BACKOFF)) - 1]
            db.meta_put(f"resume:{task['id']}", str(int(at)))
            out = _retry_text(task, at, tries)
    if status in ("done", "unproven") and _transient_tries(task["id"]):
        db.meta_put(f"transient:{task['id']}", "0")      # the next failure starts its own count
    if not db.get_goal(task["goal_id"]): return          # deleted while this task was running
    db.add_version(task["id"], task.get("output"))       # keep what this replaces
    db.update_task(task["id"], status, out)
    _refresh_goal_report(task["goal_id"])
    # The shared memory, written at the one place every task passes through. A finished task records the file the
    # next one can open and a line saying what is in it; a task that stopped records why, so the next attempt does
    # not walk into the same wall.
    _line = " ".join((out or "").split())[:240]
    if status == "done" and task.get("artefact"):
        remember(task["goal_id"], "artefact", task["artefact"], _line, emp["name"])
    elif status in ("blocked", "unproven"):
        remember(task["goal_id"], "failed_attempt", task["title"], f"{task['title']}: {_line}", emp["name"])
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


def goal_status(tasks, delivered=False):
    """The goal's state, from the same rows the report is read from.

    A task parked on the provider is a wait, and a goal whose only unfinished work is parked is waiting too. It used
    to be "needs_attention" unless *every* task was waiting, so a goal with one finished file and three parked tasks
    asked the customer to look at something that needed nothing from them - the alarm that teaches people to ignore
    alarms. Only work that a person can act on makes a goal need attention.
    """
    if delivered: return "done"
    rest = [t for t in tasks if t["status"] != "done"]
    if rest and all(t["status"] == "waiting" for t in rest): return "queued"
    return "needs_attention"


def resume_at(goal_id):
    """The soonest time this goal comes back by itself: its own park time, or the latest parked task's."""
    at = goal_resume_at(goal_id)
    try:
        for t in db.list_tasks(goal_id):
            if t["status"] != "waiting": continue
            row = db.q1("SELECT v FROM meta WHERE k=?", (f"resume:{t['id']}",)) or {}
            try: at = max(at, float(row.get("v") or 0))
            except (TypeError, ValueError): pass
    except Exception:
        pass
    return at


def board_report(goal_id, tasks, arabic=False):
    """What actually happened, read from the board rather than from the last thing that failed.

    A goal whose review call failed took the reviewer's own sentence - "the model did not answer, so nothing was
    planned and nothing ran" - as its report, while its board showed three tasks and a finished file. A reader
    believes a report over a table, so a report that contradicts its own evidence is worse than no report. This is
    built from the rows: what finished, which files exist, what is still waiting and when it comes back."""
    done = [t for t in tasks if t["status"] == "done"]
    waiting = [t for t in tasks if t["status"] == "waiting"]
    files = [t["artefact"] for t in done if t.get("artefact")]
    at = 0
    for t in waiting:
        row = db.q1("SELECT v FROM meta WHERE k=?", (f"resume:{t['id']}",)) or {}
        try: at = max(at, float(row.get("v") or 0))
        except (TypeError, ValueError): pass
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(at)) if at else ""
    # A task that ran and came back unproven is not a task that did not run. Counting only done and waiting made the
    # report say "no task ran" over a board where three tasks had run and one had produced a file.
    unproven = [t for t in tasks if t["status"] in ("unproven", "blocked")]
    if arabic:
        parts = [f"خلصت {len(done)} من {len(tasks)} مهمة."]
        if files: parts.append("الملفات: " + "، ".join(files) + ".")
        if unproven: parts.append(f"{len(unproven)} مهمة اشتغلت ومااتأكدتش من نتيجتها (ناقصة دليل).")
        if waiting:
            parts.append(f"{len(waiting)} مهمة مستنية المزوّد" + (f"، وهترجع لوحدها حوالي **{when}**" if when else "") + ".")
        if not done and not waiting and not unproven: parts.append("مفيش مهمة اشتغلت.")
        parts.append("مفيش حاجة اتخصمت.")
        return " ".join(parts)
    parts = [f"{len(done)} of {len(tasks)} tasks finished."]
    if files: parts.append("Files: " + ", ".join(files) + ".")
    if unproven: parts.append(f"{len(unproven)} task(s) ran but their result was not proven.")
    if waiting:
        parts.append(f"{len(waiting)} task(s) are waiting on the provider" + (f" and resume around **{when}**" if when else "") + ".")
    if not done and not waiting and not unproven: parts.append("No task ran.")
    parts.append("Nothing was charged.")
    return " ".join(parts)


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
        # The shared memory first: a teammate's whole report pasted into every later prompt was the biggest token
        # line in a goal. The paste stays as the fallback for a goal whose facts are not written yet.
        ctx = facts_digest(goal_id) or upstream_text(None, finished)
        _in_company(tenant, user, llm, ctx)(t)
        if not db.get_goal(goal_id): return db.get_goal(goal_id)      # deleted or reset while the task ran
        finished = [t for t in db.list_tasks(goal_id) if t["status"] == "done"]
    tasks = db.list_tasks(goal_id)
    outs = "\n\n".join(f"## {db.get_employee(t['owner_id'])['name']} — {t['title']} [{t['status']}]"
                        + (f"\nFile: {t['artefact']}" if t.get("artefact") else "\nFile: none")
                        + f"\n{t['output']}" for t in tasks)
    ar = bool(AR.search(goal.get("text") or ""))
    try:
        _llm_module().set_phase("review")
        rep = run_agent(gm, REVIEW.format(goal=goal["text"], outputs=outs), llm, goal_id)
        _llm_module().set_phase("task")
        text = (rep.text or "").strip()
        # A reviewer that could not answer is not a report about the work: the board is. Taking its sentence as the
        # goal's report is how a goal with three tasks and a finished file said "nothing was planned and nothing ran".
        if getattr(rep, "status", "ok") != "ok" or not text:
            text = board_report(goal_id, tasks, arabic=ar)
    except Exception as e:
        # The work is finished; the report is not. Saying so closes the goal. Letting the exception out
        # leaves it "in_progress" for ever, which is the worst of both: the user waits, and nothing says why.
        text = board_report(goal_id, tasks, arabic=ar)
        note = ("(the General Manager could not write the report: %s: %s)" % (type(e).__name__, e)) if not ar else \
               "(مدير المكتب ما قدرش يكتب التقرير: %s: %s)" % (type(e).__name__, e)
        db.update_goal(goal_id, "needs_attention", text + "\n\n" + note)
        events.emit("report", goal_id=goal_id, text=text, agent_id=gm["id"])
        return db.get_goal(goal_id)
    # The goal's own report is derived from the rows (see _refresh_goal_report), so the reviewer's text is kept
    # beside it rather than inside it: same sentence every read, and the review still readable on its own.
    try: db.meta_put(f"review:{goal_id}", text)
    except Exception: pass
    text = text + budget_note(tasks, goal.get("text", ""))
    missing = artefacts.missing_in(tasks)
    text = text + integrity_note(tasks, missing, goal.get("text", ""))
    delivered = all(t["status"] == "done" for t in tasks) and not missing
    status = goal_status(tasks, delivered)
    db.update_goal(goal_id, status, text)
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


def _plan_note(goal_id, why, text):
    """Keep why a plan did not arrive, with the model's own words. Without it a goal sat on "planning" for minutes
    and the only thing anyone could say was that it was still planning."""
    PLAN_ERRORS.append({"ts": int(time.time()), "goal_id": goal_id, "error": why,
                        "reply": (text or "")[:600], "where": "plan_once"})
    del PLAN_ERRORS[:-5]


def _resolve_owner(text):
    """Who the plan meant. The roster line is "Name — Role", and a model that copies it whole still means a person."""
    text = str(text or "").strip()
    if not text: return None
    who = db.employee_by_role(text)
    if who: return who
    for part in re.split(r"\s*[\u2014\u2013\-:|/]\s*", text):
        part = part.strip()
        if part:
            who = db.employee_by_role(part)
            if who: return who
    return None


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
        who = _resolve_owner(owner)
        if who is None:
            # The roster is printed as "Name — Role" and the planner copied that whole line into the owner field,
            # so every task was refused by create_task and the goal died with no plan. A name on the roster, written
            # any of the ways a person writes it, is the same person.
            rejected.append(f'the plan named "{owner}", who is not on the roster')
            continue
        if who and _needs_web(title, desc) and "web_search" not in (who.get("tools") or []):
            rejected.append(f'"{title}" needs the web and was assigned to {who["name"]} ({who["role"]}), '
                            f'who has no web_search tool. Research goes to a role that has it.')
            continue
        res = tool_mod.REGISTRY["create_task"].fn(_PlanCtx(gm, goal_id),
                                                  {"owner": owner, "title": title, "description": desc})
        if isinstance(res, str) and res.startswith("Error"):
            rejected.append(f'"{title}" was not created: {res}')     # counted only when it really exists
            continue
        made += 1
    return made, rejected


def plan_key(gm, goal_text):
    """A digest of the three things a plan depends on: the office, the team that will do it, and the words asked.

    The team is part of the key because the same sentence planned for a different roster is a different plan, and a
    cached one would hand work to a role that no longer exists. Normalising the words keeps a trailing space or a
    doubled space from buying the same plan twice."""
    import hashlib
    roster = roster_text(gm["id"])
    words = " ".join(str(goal_text or "").lower().split())
    return hashlib.sha1(((tenancy.active() or "") + "|" + roster + "|" + words).encode("utf-8")).hexdigest()


def plan_once(gm, goal_text, llm, goal_id):
    """The whole plan from one model call.

    The tool-calling plan made the General Manager create tasks one round trip at a time: four tasks took minutes
    of wall clock, and the board said "planning" the whole time with nothing moving, which reads as broken even
    while the work is happening. One call returns the plan as data: it is faster, and the plan can be read and
    judged in one place instead of being reconstructed from a chat log."""
    prompt = PLAN_JSON.format(goal=goal_text, roster=roster_text(gm["id"]), n=config.MAX_TASKS_PER_GOAL)
    key = plan_key(gm, goal_text)
    cached = db.plan_cache_get(key)
    if cached:
        try: payload = json.loads(cached)
        except Exception: payload = None
        if payload:
            made, rejected = _plan_tasks(payload, gm, goal_id)
            if made:
                # The same request, answered from the stored plan: no model call, no plan tokens. Recorded in the
                # audit trail as what it is, because a plan that appears without a call must not look like one.
                try: db.log_tool(None, gm["id"], "plan", {"goal": goal_text[:300], "cached": True},
                                 f"{made} task(s) from a stored plan", goal_id)
                except Exception: pass
                return made, rejected
    _llm_module().set_phase("plan")
    r = llm.complete("You are the General Manager of a small company. You answer with JSON.",
                     [{"role": "user", "content": prompt}], None, None, 2500)
    text = "".join(getattr(b, "text", "") for b in (getattr(r, "blocks", None) or [])
                   if getattr(b, "type", "") == "text").strip() or (getattr(r, "text", "") or "").strip()
    # The planner's own reply, kept where a restart cannot lose it. "The planner returned nothing" is not a
    # diagnosis: the reply says whether it refused, wrote prose, or was cut off, and that decides the fix.
    try:
        db.meta_put("last_plan_reply", (text or "")[:2000])
        db.meta_put("last_plan_stop", str(getattr(r, "stop_reason", "") or ""))
    except Exception:
        pass
    if getattr(r, "stop_reason", "") == "max_tokens":
        # A cut-off plan is not a plan - but it is also the one failure nobody can guess from the outside, so what
        # the model actually sent is kept for the operator instead of leaving "planning" on the board.
        _plan_note(goal_id, "the plan reply was cut off at the output limit", text)
        return 0, []
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start: text = text[start:end + 1]
    try: payload = json.loads(text)
    except Exception:
        _plan_note(goal_id, "the plan reply was not JSON", text)
        return 0, []
    made, rejected = _plan_tasks(payload, gm, goal_id)
    if made:
        # Stored only after it produced tasks: a reply that planned nothing is not worth repeating, and caching it
        # would make the second attempt fail the same way with no model call to blame.
        db.plan_cache_put(key, json.dumps(payload, ensure_ascii=False))
    if not made: _plan_note(goal_id, "the plan JSON carried no usable tasks", text)
    # The planner stopped appearing in the audit trail the day planning became one JSON reply instead of a
    # create_task tool call per task: the export named every employee except the one who decided the work. The
    # record says what he did, in the same table as everyone else.
    try:
        db.log_tool(None, gm["id"], "plan", {"goal": goal_text[:300]},
                    f"{made} task(s) planned" + (f"; refused: {'; '.join(rejected)[:200]}" if rejected else ""),
                    goal_id)
    except Exception:
        pass
    return made, rejected


def run_goal(goal_text, llm, goal_id=None):
    goal_id = goal_id or db.create_goal(goal_text)
    gm = db.employee_by_role("General Manager")
    if not gm: raise RuntimeError("No General Manager found. Run seed first.")
    events.emit("goal_created", goal_id=goal_id, text=goal_text)
    # What is this request? A refusal, a clarifying question or a direct answer is not a plan, and
    # answering all three with a project was the most damaging thing the office could do.
    _llm_module().set_phase("classify")
    verdict = intent.classify(goal_text, llm)
    _llm_module().set_phase("plan")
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
            if db.list_tasks(goal_id):
                # The single call already created tasks before it broke. Falling through to the tool-calling planner
                # made it plan the same work again: one goal reached the board with six tasks, two of them the same
                # sentence. What exists is the plan; run it.
                events.emit("error", message=f"plan partially created for {goal_id}, executing what exists")
                return execute_goal(goal_id, llm)
            # The single call is a speed path, never a new way to fail: a planner that breaks falls back to the
            # tool-calling plan the office has always used. The traceback is kept for the operator, because
            # "plan failed" with no line number is what sent us hunting through frozen logs twice today.
            import traceback
            PLAN_ERRORS.append({"ts": int(time.time()), "goal_id": goal_id,
                                "error": f"{type(e).__name__}: {e}", "where": traceback.format_exc()[-700:]})
            del PLAN_ERRORS[:-5]
            events.emit("error", message=f"single-call plan failed for {goal_id}: {type(e).__name__}: {e}"[:400])
        if db.list_tasks(goal_id):
            # Tasks already exist, so this goal has a plan even though the single call did not return one cleanly.
            events.emit("error", message=f"plan already created for {goal_id}, executing what exists")
            return execute_goal(goal_id, llm)
        # The single call returned no usable plan. The old path answered that by letting the General Manager plan
        # again through tool calls, one round trip per task: a two-task goal spent eight minutes on the board
        # saying "planning" and reached six tasks, each step a paid model call. A goal with no plan is a goal that
        # did not start, and it says so now instead of pretending to work.
        made, rejected = plan_once(gm, goal_text + "\n\nYour previous reply was not a usable plan. Reply with the "
                                   "JSON object only, with a tasks array of at most "
                                   f"{config.MAX_TASKS_PER_GOAL} tasks.", llm, goal_id)
        if made and db.list_tasks(goal_id):
            return execute_goal(goal_id, llm)
        msg = ("مدير المكتب ما عملش خطة للهدف ده مرتين. مفيش حاجة اتشغلت ومفيش حاجة اتخصمت، والهدف لسه موجود: "
               "جرّبه تاني، أو قوله بطريقة تانية." if AR.search(goal_text or "") else
               "The General Manager did not produce a plan for this goal, twice. Nothing ran, nothing was charged, "
               "and the goal is still here: run it again, or say it in a different way.")
        events.emit("error", message=f"no plan for {goal_id}: " + " | ".join(rejected)[:400])
        db.update_goal(goal_id, "failed", msg)
        events.emit("report", goal_id=goal_id, text=msg, agent_id=gm["id"])
        return db.get_goal(goal_id)
    except Exception as e:
        # The person who typed the goal gets our sentence, not the provider's. A raw provider error carried a third
        # party's "add credits" link into the customer's report: an upsell and a spend prompt inside our product.
        # The traceback goes to the database too, because "the office is busy" with an empty in-memory log was
        # unfalsifiable: nothing said which line threw.
        import traceback as _tb
        try:
            db.meta_put("last_plan_crash", f"{type(e).__name__}: {e}\n" + _tb.format_exc()[-1500:])
        except Exception:
            pass
        events.emit("error", message=f"planning failed for {goal_id}: {type(e).__name__}: {e}")
        return plan_failed(goal_id, gm, str(e), goal_text)
    if not db.get_goal(goal_id): return db.get_goal(goal_id)
    if plan.status != "ok":
        # The model call itself failed (bad key, quota, network). The customer gets our sentence and the technical
        # reason goes to the log; the goal was never planned, so the plan does not count it as started.
        events.emit("error", message=f"planning failed for {goal_id}: {plan.error or plan.text or plan.status}"[:500])
        return plan_failed(goal_id, gm, str(plan.error or plan.text or plan.status), goal_text)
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







