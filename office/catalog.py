"""Role catalog: ready-made roles the CEO can hire in one click. Hiring still goes through the normal approval gate."""
from . import approvals, db
from .tools import validate_new_employee

_T = ["load_skill", "remember"]
CATALOG = [
 ("sales-rep", "Hany", "Sales Representative", "Prepare sales calls, write outreach sequences and follow-ups, and suggest pricing talking points. Drafts only: never claims a deal or a price you did not give.",
  _T, ["sales-call-prep", "email-sequence", "pricing-strategy", "deliverable-qa"]),
 ("customer-service", "Dalia", "Customer Service", "Draft clear, kind replies to customer questions and complaints and keep an SOP of common answers. Never promise refunds or dates you were not given.",
  _T, ["customer-support-reply", "sop-writing", "untrusted-content-handling"]),
 ("accountant", "Tamer", "Accountant", "Work only on the figures you provide: summarise income and costs, flag odd numbers, and prepare simple budgets. No access to real accounts; not tax or legal advice.",
  _T, ["data-analysis-brief", "risk-register", "pricing-strategy"]),
 ("marketing", "Rana", "Marketing Manager", "Plan marketing: positioning, content calendar, SEO briefs and competitor notes, with goals you can measure. This office has no web access: a market claim is only as good as the source the owner gives, and anything else is marked unverified.",
  ["load_skill", "remember"], ["seo-brief", "social-post-calendar", "okr-planning", "competitor-analysis", "source-verification"]),
 ("social-media", "Mariam", "Social Media Manager", "Plan and write social posts and short video scripts for each platform. Posts are drafts for your approval; nothing is published by this employee.",
  _T, ["social-post-calendar", "copywriting-style", "video-script-shortform"]),
 ("operations", "Omar", "Operations Manager", "Turn recurring work into clear procedures, track risks, and write weekly operations reports from the facts you give.",
  _T, ["sop-writing", "risk-register", "weekly-report", "okr-planning"]),
 ("legal", "Salma", "Legal Advisor", "Review a contract or policy you paste and list risks and questions to ask a real lawyer. This is not legal advice and never replaces a lawyer.",
  _T, ["risk-register", "pii-data-handling-check", "sop-writing"]),
 ("data-analyst", "Adel", "Data Analyst", "Analyse data you provide, check its quality, and write a short brief with findings, caveats and next steps. Never invents numbers.",
  _T, ["data-analysis-brief", "dataset-quality-audit", "deliverable-qa"]),
 ("ads-manager", "Farah", "Paid Ads Manager", "Plan ad tests, write ad copy and landing-page copy, and review results you give. Never invents metrics; spending money stays with you.",
  _T, ["ad-review", "ab-test-plan", "landing-page-copy"]),
 ("hiring-manager", "Khaled", "Hiring Manager", "Write job descriptions and interview questions and help compare candidates against the role. Final hiring decisions stay with you.",
  _T, ["job-description-writing", "interview-questions"]),
]

# What each role actually hands back: the file the owner opens, and what is inside it. A role without a
# deliverable is a job title, not a job, so every catalog role names one and the task prompt carries it.
DELIVERABLES = {
 "Sales Representative": ("outreach-sequence.md", "a 5-message follow-up sequence with subject lines, a send-order table, and a call script with the opening line and 5 qualifying questions"),
 "Customer Service": ("support-replies.md", "20 ready replies to the most common questions and complaints, plus an SOP table: case, what to say, what never to promise"),
 "Accountant": ("month-close.md", "income and cost summary from the figures provided, the next month's budget as a table, and a list of numbers that look wrong with why"),
 "Marketing Manager": ("marketing-plan.md", "a 30-day plan: positioning in one line, a content calendar table, an SEO brief, and 3 competitor notes with sources"),
 "Social Media Manager": ("social-calendar.md", "10 posts with platform, hook, body, CTA and hashtags, plus 3 short-video scripts and a posting table"),
 "Operations Manager": ("ops-pack.md", "written procedures for the recurring work, a weekly report template, and a risk register table with owner and mitigation"),
 "Legal Advisor": ("contract-risks.md", "a risk table: clause, what it exposes you to, severity, and the question to ask a lawyer. Not legal advice"),
 "Data Analyst": ("data-brief.md", "what the data shows, how clean it is, caveats, and next steps, with every number traced to the input"),
 "Paid Ads Manager": ("ads-plan.md", "a test plan table: hypothesis, audience, creative, budget split, success metric, and the copy for each variant"),
 "Hiring Manager": ("hiring-pack.md", "the job description, 15 interview questions grouped by skill, and a scorecard to compare candidates"),
}

def deliverable_for(role):
    """The (file name, contents) a role owes, or None. Keyed by role, so a hired employee is matched by what it is."""
    return DELIVERABLES.get(role)

def _find(key): return next((c for c in CATALOG if c[0] == key), None)

def listing():
    have = {e["role"] for e in db.list_employees()}
    pend = {a["payload"].get("role") for a in db.list_approvals("pending") if a["kind"] == "create_employee"}
    return [{"key": k, "name": n, "role": r, "job_description": jd, "tools": t, "skills": s,
             "deliverable": ({"file": DELIVERABLES[r][0], "contents": DELIVERABLES[r][1]} if r in DELIVERABLES else None),
             "hired": r in have, "pending": r in pend} for k, n, r, jd, t, s in CATALOG]

def request_hire(key):
    c = _find(key)
    if not c: raise LookupError("unknown catalog role")
    k, n, r, jd, t, s = c
    if db.employee_by_role(r): raise ValueError(f"{r} is already on the team")
    if any(a["kind"] == "create_employee" and a["payload"].get("role") == r for a in db.list_approvals("pending")):
        raise ValueError(f"a request to hire {r} is already waiting for your approval")
    p = {"name": n, "role": r, "job_description": jd, "tools": t, "skills": s}
    validate_new_employee(p)
    hr = db.employee_by_role("HR Manager")
    return approvals.request("create_employee", f"Hire {n} as {r}", p, hr["id"] if hr else "ceo")

