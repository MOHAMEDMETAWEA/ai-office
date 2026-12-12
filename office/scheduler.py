"""Interval scheduler: due schedules become a goal with one task for the owner (e.g. daily research digest)."""
import threading, time
from . import db, events
from .orchestrator import execute_goal

def run_schedule(s, llm):
    emp = db.get_employee(s["employee_id"])
    if not emp: return None
    gid = db.create_goal(f"Scheduled: {s['name']}", "in_progress")
    t = db.create_task(gid, s["name"], s["prompt"], emp["id"], emp["id"])
    if t is None: return
    events.emit("task_created", task=t, owner=emp["name"], owner_id=emp["id"], creator_id=emp["id"], scheduled=True)
    return execute_goal(gid, llm)

def tick(llm, now=None):
    now, ran = now or time.time(), []
    for s in db.due_schedules(now):
        db.update("schedules", s["id"], next_run=now + s["interval_s"])     # advance first: never double-run on failure
        try: run_schedule(s, llm); ran.append(s["id"])
        except Exception as e: events.emit("error", message=f"schedule {s['name']}: {e}")
    return ran

class Scheduler(threading.Thread):
    def __init__(self, llm_factory, every=15):
        super().__init__(daemon=True); self.f, self.every, self.stop_ev = llm_factory, every, threading.Event()
    def run(self):
        while not self.stop_ev.wait(self.every):
            try: tick(self.f())
            except Exception as e: events.emit("error", message=f"scheduler: {e}")
