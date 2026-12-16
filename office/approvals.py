"""Human-in-the-loop gate. Agents REQUEST; only the CEO's approve() executes the side effect."""
from . import db, events, providers, skills

HANDLERS = {}
def handler(kind):
    def deco(fn): HANDLERS[kind] = fn; return fn
    return deco

def request(kind, summary, payload, requested_by):
    a = db.create_approval(kind, summary, payload, requested_by)
    events.emit("approval_requested", approval=a, agent_id=requested_by)
    return a

def approve(aid):
    a = db.get_approval(aid)
    if not a: raise ValueError("approval not found")
    if a["status"] != "pending": raise ValueError(f"approval already {a['status']}")
    try:
        result = str(HANDLERS[a["kind"]](a["payload"]))
    except Exception as e:
        db.resolve_approval(aid, "failed", str(e)); events.emit("approval_resolved", approval_id=aid, status="failed", error=str(e)); raise
    db.resolve_approval(aid, "approved", result)
    events.emit("approval_resolved", approval_id=aid, status="approved", result=result)
    return db.get_approval(aid)

def reject(aid, reason=""):
    a = db.get_approval(aid)
    if not a or a["status"] != "pending": raise ValueError("approval not found or not pending")
    db.resolve_approval(aid, "rejected", reason); events.emit("approval_resolved", approval_id=aid, status="rejected")
    return db.get_approval(aid)

@handler("create_employee")
def _emp(p):
    from .tools import validate_new_employee
    from .seed import with_evidence
    validate_new_employee(p)
    # Every employee delivers work as a file, so every employee gets the one tool that writes one. This is the
    # single place a new employee is created, so a role hired from the catalog or from the starter-team suggestion
    # cannot arrive without it: a role that cannot write a file can never prove a task, and the evidence gate
    # would mark all of its work unproven for ever.
    e = db.create_employee(p["name"], p["role"], p["job_description"], with_evidence(p["tools"]), p.get("skills", []))
    events.emit("employee_created", employee=e); return f"Employee {e['name']} created ({e['id']})"

@handler("update_jd")
def _jd(p):
    if not db.get_employee(p["employee_id"]): raise ValueError("employee not found")
    db.update("employees", p["employee_id"], job_description=p["job_description"]); return "Job description updated"

@handler("create_skill")
def _skill(p): skills.write_skill(p["name"], p["description"], p["body"]); return f"Skill '{p['name']}' created"

@handler("calendar_event")
def _cal(p): e = providers.calendar().create(p["title"], p["start"], p["end"], p.get("attendees")); return f"Event {e['id']} created"

@handler("send_email")
def _mail(p): d = providers.mailbox().send(p["draft_id"]); return f"Email sent to {d['to']}"
