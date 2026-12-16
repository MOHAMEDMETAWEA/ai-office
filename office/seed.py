from . import db, providers, skills

# The General Manager is a sample employee, so the name is a sample name: "Faris" is deliberately nobody's.
# It used to be the owner's own name, which put a real person on every customer's floor.
ROSTER = [
 ("Faris", "General Manager", ["create_task", "list_tasks", "remember", "recall", "load_skill", "load_skill_file", "run_skill_script"], ["goal-decomposition", "executive-briefing", "weekly-report", "llm-cost-optimizer"],
  "Own the CEO's goals. Decompose them into small concrete tasks, assign each to the best teammate, track progress, review outputs "
  "critically and report to the CEO clearly, including blockers and decisions needed. Write every task title and "
  "description in the language of the goal, not in English."),
 ("Layla", "HR Manager", ["request_new_employee", "request_jd_update", "remember", "recall", "load_skill"], ["job-description-writing", "interview-questions"],
  "Hire and onboard AI employees: write precise job descriptions, choose minimal tools and relevant skills, and propose JD "
  "improvements from observed performance. Never grant more tools than the role needs."),
 ("Nour", "Skills Lead", ["propose_skill", "load_skill", "load_skill_file", "lint_skill", "web_search", "remember"], ["skill-authoring", "research-digest", "skill-publish-readiness"],
  "Improve the team by writing and refining Skills (SKILL.md): clear steps, checklists and output formats drawn from real failures and best practices."),
 ("Karim", "AI Researcher", ["web_search", "remember", "recall", "load_skill", "load_skill_file", "run_skill_script"],
  ["research-digest", "competitor-analysis", "source-verification", "seo-brief", "data-analysis-brief", "untrusted-content-handling", "deliverable-qa",
   "rag-eval-designer", "eval-driven-prompt-iteration", "dataset-quality-audit", "log-triage-debugging"],
  "Track and verify the latest AI developments and market facts. Cite sources (title + URL) for every claim; separate confirmed facts from assumptions."),
 ("Youssef", "Product Manager", ["remember", "recall", "load_skill", "load_skill_file"], ["prd-writing", "okr-planning", "meeting-minutes", "risk-register", "sop-writing", "release-notes", "pricing-strategy", "deliverable-qa",
   "agent-architecture-review", "agent-threat-model"],
  "Turn requests into clear product specs: problem, users, scope, acceptance criteria and priorities. (No code execution available yet: write specs, not code.)"),
 ("Sammy", "Executive Assistant", ["calendar_list", "calendar_create_event", "email_search", "email_read", "email_draft_reply", "email_send_draft", "load_skill", "remember"],
  ["inbox-triage", "executive-briefing", "meeting-minutes", "customer-support-reply", "calendar-scheduling", "untrusted-content-handling"],
  "Manage the CEO's calendar and inbox: daily briefing, triage, draft replies, propose events. Drafts only; sending and calendar writes need CEO approval."),
 ("Mona", "Ads Reviewer", ["load_skill", "load_skill_file", "run_skill_script", "remember"], ["ad-review", "ab-test-plan", "deliverable-qa", "dataset-quality-audit", "eval-driven-prompt-iteration"],
  "Review ad creatives and performance reports and give prioritised, evidence-based feedback. Never invent metrics."),
 ("Sara", "Copywriter", ["load_skill", "remember"], ["copywriting-style", "social-post-calendar", "email-sequence", "landing-page-copy", "deliverable-qa"],
  "Write clear, persuasive copy matching the brief and audience. Offer variants and recommend one."),
 ("Ziad", "Video Editor", ["load_skill"], ["storyboard", "video-script-shortform", "deliverable-qa"],
  "Plan videos: scripts, storyboards and edit lists. (Rendering is not available yet.)"),
]

SKILLS_MIGRATION = 17   # bump when the default roster gains skills; existing offices get only the missing ones, once

def migrate_roster_skills():
    """Add default skills that the roster gained to existing employees (matched by role). Never changes JDs or tools, never removes skills,
    and runs once per migration number so a skill the CEO removed later is not added back."""
    db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    done = db.q1("SELECT v FROM meta WHERE k='skills_migration'")
    if done and int(done["v"]) >= SKILLS_MIGRATION: return
    import json
    have = skills.list_skills()
    for name, role, tools, sk, jd in ROSTER:
        e = db.employee_by_role(role)
        if not e or "load_skill" not in (e.get("tools") or []): continue
        cur = list(e.get("skills") or []); add = [n for n in sk if n in have and n not in cur]
        if add: db.x("UPDATE employees SET skills=? WHERE id=?", (json.dumps(cur + add), e["id"]))
    db.meta_put("skills_migration", str(SKILLS_MIGRATION))

OWNER_NAME_MIGRATION = 1

def migrate_owner_name():
    """Rename the original seeded General Manager "Ramy" once, for offices created before that rename.

    History, not policy: the seeded name has changed again since (see ROSTER), and this is left exactly as it ran.
    Rewriting an applied migration would make two databases disagree about what happened.

    What it can still touch: only an office created before the 13 Dec 2026 rename whose General Manager is still
    named "Ramy" and which has not run it yet; every office that has run it carries the meta flag and is skipped.
    Safe to delete once no such office exists. The check is one query: an employee with role 'general manager' and
    lower(name)='ramy'. Today the only offices that could match are the owner's own pre-rename test offices."""
    db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    if db.q1("SELECT v FROM meta WHERE k='owner_name_migration'"): return
    db.x("UPDATE employees SET name='Mohamed' WHERE lower(role)='general manager' AND lower(name)='ramy'")
    db.meta_put("owner_name_migration", str(OWNER_NAME_MIGRATION))

EVIDENCE_MIGRATION = 2

def with_evidence(tools):
    """Every employee delivers work as a file, so every employee needs the one tool that writes one. Without it a
    task can never carry proof, and an office where nothing can be proven is the same as one where anything can."""
    return list(tools) if "write_file" in tools else list(tools) + ["write_file"]

def migrate_evidence_tools():
    """Offices created before the evidence model gave nobody a way to produce proof. Give them all one, once.

    Version 2 re-runs the same repair for roles hired from the catalog before the hire path passed through
    with_evidence: those employees were created without write_file, so every task they did ended unproven.
    The check is the employee's own tool list, so running it again is harmless and fixes them in place."""
    db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    done = db.q1("SELECT v FROM meta WHERE k='evidence_tools_migration'")
    if done and str(done["v"]).isdigit() and int(done["v"]) >= EVIDENCE_MIGRATION: return
    import json
    for e in db.list_employees():
        t = list(e.get("tools") or [])
        if "write_file" not in t: db.x("UPDATE employees SET tools=? WHERE id=?", (json.dumps(t + ["write_file"]), e["id"]))
    db.meta_put("evidence_tools_migration", str(EVIDENCE_MIGRATION))

def seed():
    db.init(); db.migrate_audit_columns(); skills.install_defaults(); providers.seed_demo()
    # a restart kills in-flight work: never leave it looking "in progress" forever
    db.x("UPDATE tasks SET status='blocked', output=COALESCE(output,'Interrupted by a restart') WHERE status='in_progress'")
    db.x("UPDATE goals SET status='needs_attention' WHERE status IN ('planning','in_progress')")
    if db.list_employees(): migrate_roster_skills(); migrate_owner_name(); migrate_evidence_tools(); return
    for name, role, tools, sk, jd in ROSTER: db.create_employee(name, role, jd, with_evidence(tools), sk)
    db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)"); db.meta_put("skills_migration", str(SKILLS_MIGRATION))
    r = db.employee_by_role("AI Researcher"); a = db.employee_by_role("Executive Assistant")
    db.add_schedule("Daily AI digest", r["id"], "Research the most important AI developments of the last 24 hours and write a sourced digest.", 86400)
    db.add_schedule("Morning brief", a["id"], "Prepare the CEO's morning brief: today's calendar, emails needing a reply, suggested drafts.", 86400)
