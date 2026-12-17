import json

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
 ("Nour", "Skills Lead", ["propose_skill", "load_skill", "load_skill_file", "lint_skill", "remember"], ["skill-authoring", "research-digest", "skill-publish-readiness"],
  "Improve the team by writing and refining Skills (SKILL.md): clear steps, checklists and output formats drawn from real failures and best practices."),
 ("Youssef", "Product Manager", ["remember", "recall", "load_skill", "load_skill_file"], ["prd-writing", "okr-planning", "meeting-minutes", "risk-register", "sop-writing", "release-notes", "pricing-strategy", "deliverable-qa",
   "agent-architecture-review", "agent-threat-model"],
  "Turn requests into clear product specs: problem, users, scope, acceptance criteria and priorities. (No code execution available yet: write specs, not code.)"),
 ("Sammy", "Drafts Writer", ["load_skill", "remember"],
  ["inbox-triage", "executive-briefing", "meeting-minutes", "customer-support-reply", "calendar-scheduling", "untrusted-content-handling"],
  "Write drafts of emails, replies and meeting notes from text the owner pastes in. This office has no inbox, no calendar and no way to send anything: every draft is a file the owner copies out and sends themselves."),
 ("Mona", "Ads Reviewer", ["load_skill", "load_skill_file", "run_skill_script", "remember"], ["ad-review", "ab-test-plan", "deliverable-qa", "dataset-quality-audit", "eval-driven-prompt-iteration"],
  "Review ad creatives and performance reports and give prioritised, evidence-based feedback. Never invent metrics."),
 ("Sara", "Copywriter", ["load_skill", "remember"], ["copywriting-style", "social-post-calendar", "email-sequence", "landing-page-copy", "deliverable-qa"],
  "Write clear, persuasive copy matching the brief and audience. Offer variants and recommend one."),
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

def _tools_of(e):
    """An employee row's tool list, whichever way the database layer handed it over: a JSON column comes back as a
    list on one driver and as a JSON string on another, and a migration that guesses wrong takes the office down."""
    t = e.get("tools") or []
    return json.loads(t) if isinstance(t, str) else list(t)

HONEST_ROLES_MIGRATION = 1

def migrate_honest_roles():
    """Retire every role whose title promised something this office cannot do.

    Three roles shipped with no working tool behind the promise: an assistant whose inbox and calendar were two
    local JSON files with invented messages, a researcher whose search tool only exists on a provider this
    deployment does not use, and a video editor with no renderer. A title like that is discovered by the owner only
    after they trusted it, so: the drafts role stays under a name that says drafts, the other two lose the title,
    and a row that already owns work is renamed instead of deleted so its history stays readable.
    """
    db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    if db.q1("SELECT v FROM meta WHERE k='honest_roles'"): return
    FAKE = ("calendar_list", "calendar_create_event", "email_search", "email_read", "email_draft_reply", "email_send_draft")
    RETIRE = {
        "Executive Assistant": ("Drafts Writer",
            "Write drafts of emails, replies and meeting notes from text the owner pastes in. This office has no "
            "inbox, no calendar and no way to send anything: every draft is a file the owner copies out and sends "
            "themselves.", FAKE),
        "AI Researcher": ("Research Writer",
            "Write research from the material the owner provides. This office has no web access: every claim must be "
            "traceable to a file or text the owner gave, and anything else is marked unverified.", ("web_search",)),
        "Video Editor": ("Video Planner",
            "Plan videos: scripts, storyboards and edit lists. This office cannot render or edit video.", ()),
    }
    for old, (new, jd, drop) in RETIRE.items():
        for e in db.q("SELECT id, tools FROM employees WHERE role=?", (old,)):
            owns = db.q1("SELECT count(*) AS n FROM tasks WHERE owner_id=?", (e["id"],))["n"]
            if old != "Executive Assistant" and not owns:
                db.x("DELETE FROM employees WHERE id=?", (e["id"],)); continue
            tools = [t for t in _tools_of(e) if t not in drop]
            db.update("employees", e["id"], role=new, job_description=jd, tools=tools)
    for role in ("Skills Lead", "Marketing Manager"):
        for e in db.q("SELECT id, tools FROM employees WHERE role=?", (role,)):
            tools = [t for t in _tools_of(e) if t != "web_search"]
            if len(tools) != len(_tools_of(e)): db.update("employees", e["id"], tools=tools)
    db.meta_put("honest_roles", str(HONEST_ROLES_MIGRATION))

def seed():
    db.init(); db.migrate_audit_columns(); skills.install_defaults(); providers.seed_demo()
    # a restart kills in-flight work: never leave it looking "in progress" forever
    db.x("UPDATE tasks SET status='blocked', output=COALESCE(output,'Interrupted by a restart') WHERE status='in_progress'")
    db.x("UPDATE goals SET status='needs_attention' WHERE status IN ('planning','in_progress')")
    if db.list_employees(): migrate_roster_skills(); migrate_owner_name(); migrate_evidence_tools(); migrate_honest_roles(); return
    for name, role, tools, sk, jd in ROSTER: db.create_employee(name, role, jd, with_evidence(tools), sk)
    db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)"); db.meta_put("skills_migration", str(SKILLS_MIGRATION))
    # The two standing schedules follow the work, not a title: whichever role owns research or drafts gets them, and
    # an office whose team has neither gets no schedule instead of a crash. Naming a role that is not on the roster
    # used to take seeding down for every new office, which is how an empty demo room happens.
    r = db.employee_by_role("Research Writer") or db.employee_by_role("Product Manager")
    a = db.employee_by_role("Drafts Writer")
    if r: db.add_schedule("Daily AI digest", r["id"], "Research the most important AI developments of the last 24 hours and write a sourced digest.", 86400)
    if a: db.add_schedule("Morning brief", a["id"], "Prepare the CEO's morning brief: what needs a reply today, and the drafts for it.", 86400)


SHOWCASE_GOAL = "خطة إطلاق اشتراك قهوة لشهر ديسمبر"

# What the demo office shows a stranger in the first second: four deliverables you can open, one task that
# finished without one, and two whose files are gone. Written once, as rows, with no model call.
SHOWCASE_TASKS = [
 ("أبحاث سوق اشتراكات القهوة في القاهرة", "Product Manager", "coffee-subscription-market-research-2026-12-15.md",
  "# أبحاث سوق اشتراكات القهوة - القاهرة\n\n## الخلاصة\nسوق الاشتراكات الشهرية للقهوة المختصة في القاهرة لسه صغير، "
  "والطلب بيتركّز في مناطق محددة (المعادي، الزمالك، مدينة نصر).\n\n## ما وجدناه\n- ثلاث علامات محلية بتقدم اشتراك شهري، "
  "أسعارها بين ٤٥٠ و٧٥٠ جنيه.\n- أكتر شكوى متكررة: التوصيل بيتأخر أسبوع.\n- العميل بيسأل عن حبة واحدة ثابتة، مش تنويع.\n\n"
  "## الخلاصة التنفيذية\nابدأ باشتراك حبة واحدة، تسليم أسبوعي ثابت، وسعر واحد واضح.", "proof"),
 ("استراتيجية التموضع والتسعير", "Product Manager", "coffee-subscription-positioning-2026-12-15.md",
  "# التموضع والتسعير\n\n## التموضع\n«قهوتك الأسبوعية، محمّصة قبل ما توصلك بيومين».\n\n## التسعير\n| الخطة | السعر | "
  "المحتوى |\n|---|---|---|\n| أسبوعي | ١٤٠ ج | ٢٥٠ جم |\n| شهري | ٥٢٠ ج | ١ كجم على ٤ دفعات |\n\n## المخاطر\nهامش الحبة "
  "المحمّصة لازم يتأكد من فاتورة المحمّص قبل الإطلاق.", "proof"),
 ("محتوى خطة الإطلاق", "Copywriter", "launch-plan-2026-12-16.md",
  "# خطة إطلاق صفحة واحدة\n\n## الرسالة\nقهوة طازة كل أسبوع، من غير ما تفتكر.\n\n## الأصول\n- عنوان الصفحة\n- "
  "ثلاث بوستات\n- رسالة واتساب واحدة\n\n## ما ينقص\nالأسعار النهائية، ورقم طلب الواتساب، وعنوان الفرع.", "proof"),
 ("مراجعة إعلانية للمحتوى", "Ads Reviewer", "ad-review-launch-plan-2026-12-16.md",
  "# مراجعة الإعلان\n\n| المشكلة | الدليل | الإصلاح | الأولوية |\n|---|---|---|---|\n| سعرين مختلفين في نفس الحملة | "
  "بوست ٢ يقول ٢٠٪ وبوست ٣ يقول ١٥٪ | رقم واحد في كل الأصول | عالية |\n| مفيش موعد نهائي | مفيش تاريخ في أي أصل | "
  "أضف نهاية العرض | متوسطة |\n\nالحكم: **مش موافق للنشر** لحد ما السعر يتوحّد.", "proof"),
 ("تجميع خطة الإطلاق في صفحة واحدة", "Drafts Writer", None,
  "تم تجميع نسخة واحدة من خطة الإطلاق، لكن الملف النهائي لم يُكتب: المهمة انتهت قبل حفظ المستند.", "unproven"),
 ("مسح الأخبار التقنية للصباح", "Product Manager", "morning-brief-2026-12-15.md",
  "ملخص صباحي أُعد صباح ١٥ ديسمبر. الملف كان موجودًا وقت التنفيذ.", "missing"),
 ("تجميع ملخص الصباح التنفيذي", "Drafts Writer", "morning-brief-2026-12-15.md",
  "ملخص تنفيذي أُعد لنفس الصباح. الملف كان موجودًا وقت التنفيذ.", "missing"),
]

def seed_showcase():
    """Write the demo office's board once. Idempotent through a meta flag, so a restart does not double it."""
    from . import artefacts
    db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    if db.q1("SELECT v FROM meta WHERE k='showcase_seeded'"): return False
    gm = db.employee_by_role("General Manager")
    if not gm: return False
    gid = db.create_goal(SHOWCASE_GOAL, "needs_attention")
    for title, role, fname, body, kind in SHOWCASE_TASKS:
        owner = db.employee_by_role(role)
        if not owner: continue
        t = db.create_task(gid, title, body[:200], owner["id"], gm["id"])
        if not t: continue
        db.update_task(t["id"], "unproven" if kind == "unproven" else "done", body)
        if kind == "proof" and fname:
            artefacts.write(t["id"], fname, body)
        elif kind == "missing" and fname:
            db.set_artefact(t["id"], "file", fname, fname)      # recorded, but no bytes: the board must say so
    db.update_goal(gid, "needs_attention",
                   "٤ مهام اتسلّمت بملف يفتح، مهمة خلصت من غير دليل، ومهمتين الملف بتاعهم مش موجود. "
                   "البورد بيوري الفرق بينهم بدل ما يعدّهم كلهم خلصوا.")
    db.meta_put("showcase_seeded", "1")
    return True
