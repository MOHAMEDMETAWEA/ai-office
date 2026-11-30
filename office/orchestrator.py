"""Goal lifecycle: GM plans -> owners execute in parallel -> GM reviews and reports to the CEO."""
from concurrent.futures import ThreadPoolExecutor
from . import config, db, evals, events
from .agents import run_agent

PLAN = """PLAN: The CEO gave this goal:
\"\"\"{goal}\"\"\"
Team roster:
{roster}
Break the goal into at most {n} concrete tasks and assign each to the best teammate with the create_task tool.
Hiring requests go to the HR Manager. Do not assign tasks to yourself. When done, reply with one line."""

REVIEW = """REVIEW: Goal: \"\"\"{goal}\"\"\"
Team outputs:
{outputs}
Write a short report to the CEO: what was delivered, key results, anything blocked or needing a decision."""

def roster_text(exclude_id=None):
    return "\n".join(f"- {e['name']} — {e['role']}" for e in db.list_employees() if e["id"] != exclude_id)

def work_task(task, llm):
    emp = db.get_employee(task["owner_id"])
    db.update_task(task["id"], "in_progress")
    events.emit("task_updated", task_id=task["id"], status="in_progress", owner=emp["name"], owner_id=emp["id"], goal_id=task["goal_id"])
    try:
        res = run_agent(emp, f"Overall goal: {(db.get_goal(task['goal_id']) or {}).get('text', '')}\n\nTask: {task['title']}\n\n{task['description']}\n\nReturn the finished deliverable as clean Markdown (headings, lists, tables where useful).", llm, task["goal_id"], task["id"])
        status, out = ("done" if res.status == "ok" else "blocked"), res.text
    except Exception as e:
        status, out = "blocked", f"Run failed: {e}"
    db.update_task(task["id"], status, out)
    evals.check_task(db.get_task(task["id"]), emp)
    events.emit("task_updated", task_id=task["id"], status=status, owner=emp["name"], owner_id=emp["id"], goal_id=task["goal_id"])

def execute_goal(goal_id, llm):
    """Run all backlog tasks of a goal in parallel, then have the GM review and report."""
    goal, gm = db.get_goal(goal_id), db.employee_by_role("General Manager")
    backlog = [t for t in db.list_tasks(goal_id) if t["status"] == "backlog"]
    if not backlog: return goal
    db.update_goal(goal_id, "in_progress")
    with ThreadPoolExecutor(max_workers=4) as ex: list(ex.map(lambda t: work_task(t, llm), backlog))
    tasks = db.list_tasks(goal_id)
    outs = "\n\n".join(f"## {db.get_employee(t['owner_id'])['name']} — {t['title']} [{t['status']}]\n{t['output']}" for t in tasks)
    rep = run_agent(gm, REVIEW.format(goal=goal["text"], outputs=outs), llm, goal_id)
    db.update_goal(goal_id, "done" if all(t["status"] == "done" for t in tasks) else "needs_attention", rep.text)
    events.emit("report", goal_id=goal_id, text=rep.text, agent_id=gm["id"])
    return db.get_goal(goal_id)

def run_goal(goal_text, llm, goal_id=None):
    goal_id = goal_id or db.create_goal(goal_text)
    gm = db.employee_by_role("General Manager")
    if not gm: raise RuntimeError("No General Manager found. Run seed first.")
    events.emit("goal_created", goal_id=goal_id, text=goal_text)
    try:
        run_agent(gm, PLAN.format(goal=goal_text, roster=roster_text(gm["id"]), n=config.MAX_TASKS_PER_GOAL), llm, goal_id)
    except Exception as e:
        db.update_goal(goal_id, "failed", f"Planning failed: {e}")
        events.emit("report", goal_id=goal_id, text=f"Planning failed: {e}", agent_id=gm["id"])
        return db.get_goal(goal_id)
    if not db.list_tasks(goal_id):
        db.update_goal(goal_id, "failed", "General Manager created no tasks.")
        events.emit("report", goal_id=goal_id, text="General Manager created no tasks.", agent_id=gm["id"]); return db.get_goal(goal_id)
    return execute_goal(goal_id, llm)
