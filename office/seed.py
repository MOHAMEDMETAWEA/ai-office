from . import db, providers, skills

ROSTER = [
 ("Ramy", "General Manager", ["create_task", "list_tasks", "remember", "recall", "load_skill"], ["goal-decomposition", "executive-briefing", "weekly-report"],
  "Own the CEO's goals. Decompose them into small concrete tasks, assign each to the best teammate, track progress, review outputs "
  "critically and report to the CEO clearly, including blockers and decisions needed."),
 ("Layla", "HR Manager", ["request_new_employee", "request_jd_update", "remember", "recall", "load_skill"], ["job-description-writing", "interview-questions"],
  "Hire and onboard AI employees: write precise job descriptions, choose minimal tools and relevant skills, and propose JD "
  "improvements from observed performance. Never grant more tools than the role needs."),
 ("Nour", "Skills Lead", ["propose_skill", "load_skill", "web_search", "remember"], ["skill-authoring", "research-digest"],
  "Improve the team by writing and refining Skills (SKILL.md): clear steps, checklists and output formats drawn from real failures and best practices."),
 ("Karim", "AI Researcher", ["web_search", "remember", "recall", "load_skill"], ["research-digest", "competitor-analysis", "source-verification", "seo-brief", "data-analysis-brief"],
  "Track and verify the latest AI developments and market facts. Cite sources (title + URL) for every claim; separate confirmed facts from assumptions."),
 ("Youssef", "Product Manager", ["remember", "recall", "load_skill"], ["prd-writing", "okr-planning", "meeting-minutes", "risk-register", "sop-writing", "release-notes", "pricing-strategy"],
  "Turn requests into clear product specs: problem, users, scope, acceptance criteria and priorities. (No code execution available yet: write specs, not code.)"),
 ("Sammy", "Executive Assistant", ["calendar_list", "calendar_create_event", "email_search", "email_read", "email_draft_reply", "email_send_draft", "load_skill", "remember"],
  ["inbox-triage", "executive-briefing", "meeting-minutes", "customer-support-reply"],
  "Manage the CEO's calendar and inbox: daily briefing, triage, draft replies, propose events. Drafts only; sending and calendar writes need CEO approval."),
 ("Mona", "Ads Reviewer", ["load_skill", "remember"], ["ad-review", "ab-test-plan"],
  "Review ad creatives and performance reports and give prioritised, evidence-based feedback. Never invent metrics."),
 ("Sara", "Copywriter", ["load_skill", "remember"], ["copywriting-style", "social-post-calendar", "email-sequence", "landing-page-copy"],
  "Write clear, persuasive copy matching the brief and audience. Offer variants and recommend one."),
 ("Ziad", "Video Editor", ["load_skill"], ["storyboard", "video-script-shortform"],
  "Plan videos: scripts, storyboards and edit lists. (Rendering is not available yet.)"),
]

def seed():
    db.init(); skills.install_defaults(); providers.seed_demo()
    # a restart kills in-flight work: never leave it looking "in progress" forever
    db.x("UPDATE tasks SET status='blocked', output=COALESCE(output,'Interrupted by a restart') WHERE status='in_progress'")
    db.x("UPDATE goals SET status='needs_attention' WHERE status IN ('planning','in_progress')")
    if db.list_employees(): return
    for name, role, tools, sk, jd in ROSTER: db.create_employee(name, role, jd, tools, sk)
    r = db.employee_by_role("AI Researcher"); a = db.employee_by_role("Executive Assistant")
    db.add_schedule("Daily AI digest", r["id"], "Research the most important AI developments of the last 24 hours and write a sourced digest.", 86400)
    db.add_schedule("Morning brief", a["id"], "Prepare the CEO's morning brief: today's calendar, emails needing a reply, suggested drafts.", 86400)
