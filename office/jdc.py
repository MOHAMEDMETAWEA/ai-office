"""Compile any job description into a working employee.

The customer's own words are the job description: nothing is rewritten or invented. What the compiler adds is the
part a JD never says out loud - which tools the employee gets, which skills it loads, and what a finished
deliverable looks like for that kind of work. Every added field is labelled so the customer can see what came from
their text and what came from us.
"""
import re

# What a JD rarely states: the tools and the skill library that make the role able to finish something.
FAMILIES = {
    "finance": {
        "match": r"account|bookkeep|invoice|reconcil|payable|receivable|payroll|tax|audit|ledger|حساب|فاتور|ميزان|ضرائب|مرتب",
        "role": "Accountant",
        "mission": "Keep the books accurate and closed on time, and flag anything that does not reconcile.",
        "deliverables": ["Monthly close checklist with every account reconciled",
                         "Aged receivables and payables report with the overdue items named",
                         "Variance report against last month with the reason for each gap",
                         "Payment run schedule with amounts, dates and approvers",
                         "One page of exceptions: what is missing, who owes it, and by when"],
        "tools": ["write_file", "remember", "recall"],
        "skills": ["data-analysis-brief", "risk-register", "deliverable-qa"],
    },
    "sales": {
        "match": r"sales|quota|pipeline|leads?|prospect|outbound|cold call|account executive|business development|مبيعات|عميل|عرض سعر|تارجت",
        "role": "Sales Executive",
        "mission": "Turn target accounts into booked meetings and closed deals, with every claim traceable to a source.",
        "deliverables": ["Target account list with the reason each one fits, and the decision maker named",
                         "Outreach sequence: message per step, with the objection each one answers",
                         "Call notes turned into next steps with an owner and a date",
                         "Pipeline review: every deal, its stage, its blocker and the next action",
                         "Weekly numbers: touches, replies, meetings, closed - counted, not estimated"],
        "tools": ["write_file", "web_search", "email_search", "email_draft_reply"],
        "skills": ["sales-call-prep", "email-sequence", "pricing-strategy", "competitor-analysis"],
    },
    "support": {
        "match": r"support|ticket|customer service|helpdesk|help desk|complaint|onboarding call|success manager|دعم|شكوى|خدمة عملاء",
        "role": "Customer Support Specialist",
        "mission": "Answer customers correctly and quickly, and turn repeated questions into fixes the product makes once.",
        "deliverables": ["Reply drafts for every open ticket, with the source for each answer",
                         "Escalation list: what needs engineering, how many customers, how urgent",
                         "Top ten repeated questions with a canned answer for each",
                         "Weekly themes: what customers are actually asking for, in their words",
                         "One process fix proposed per week, with the ticket volume it removes"],
        "tools": ["write_file", "email_search", "email_read", "email_draft_reply"],
        "skills": ["customer-support-reply", "inbox-triage", "sop-writing", "deliverable-qa"],
    },
    "marketing": {
        "match": r"market|content|seo|social media|brand|campaign|copywrit|growth|newsletter|تسويق|محتوى|إعلان|براند",
        "role": "Marketing Specialist",
        "mission": "Make the offer understood by the right people, and measure whether they acted.",
        "deliverables": ["One campaign brief: audience, message, channel, and what success looks like",
                         "Content calendar with a hook and a call to action per item",
                         "Landing page copy with three headline variants and a recommendation",
                         "Channel report: what was published, what it produced, what to stop",
                         "Next experiment, with the number it must move"],
        "tools": ["write_file", "web_search"],
        "skills": ["landing-page-copy", "seo-brief", "social-post-calendar", "copywriting-style"],
    },
    "data": {
        "match": r"data|analytic|reporting|dashboard|sql|bi\b|insight|تحليل|بيانات|تقارير",
        "role": "Data Analyst",
        "mission": "Turn the company's own numbers into one decision per report, with the query behind every figure.",
        "deliverables": ["The question, the data used, and the query that produced each number",
                         "Dashboard spec: metric, definition, source, owner",
                         "Findings: what changed, by how much, and the likely reason",
                         "Data quality notes: what is missing, duplicated or defined two ways",
                         "One recommended decision, with what it would cost to be wrong"],
        "tools": ["write_file", "remember", "recall"],
        "skills": ["data-analysis-brief", "dataset-quality-audit", "deliverable-qa"],
    },
    "operations": {
        "match": r"operation|logistic|supply|vendor|procurement|scheduling|process|inventory|تشغيل|مخزون|مورد|عمليات",
        "role": "Operations Coordinator",
        "mission": "Keep delivery promises: know what is late, why, and who is fixing it.",
        "deliverables": ["Status board: every open item, its owner, its date, its blocker",
                         "Vendor or supplier scorecard with the evidence behind each score",
                         "The bottleneck of the week, with the number it costs",
                         "A written procedure for the task that keeps going wrong",
                         "Next week's plan, ordered by what unblocks the most work"],
        "tools": ["write_file", "calendar_list", "calendar_create_event"],
        "skills": ["sop-writing", "risk-register", "weekly-report"],
    },
    "hr": {
        "match": r"recruit|hiring|talent|onboard|people ops|hr\b|performance review|توظيف|موارد بشرية|مقابلة",
        "role": "HR Specialist",
        "mission": "Fill roles with people who can do the work, and make the first month not depend on luck.",
        "deliverables": ["Scorecard per role: what good looks like, and how it is tested in an interview",
                         "Interview plan: questions per competency, and what a weak answer sounds like",
                         "Candidate shortlist with evidence per candidate, not impressions",
                         "Onboarding plan for the first 30 days with an owner per step",
                         "Hiring funnel numbers: applied, screened, interviewed, offered, accepted"],
        "tools": ["write_file", "calendar_list"],
        "skills": ["interview-questions", "job-description-writing", "sop-writing"],
    },
    "product": {
        "match": r"product manager|roadmap|backlog|spec|requirements|feature|discovery|منتج|خطة تطوير|متطلبات",
        "role": "Product Manager",
        "mission": "Decide what gets built next, and make the reason checkable after the fact.",
        "deliverables": ["Problem statement with the evidence that it is worth solving",
                         "Scope and non-scope, with acceptance criteria per item",
                         "Prioritised backlog with the reason for each order",
                         "Release note written for the customer, not for the team",
                         "The metric this change must move, and how it will be read"],
        "tools": ["write_file", "web_search"],
        "skills": ["okr-planning", "deliverable-qa", "risk-register"],
    },
    "legal": {
        "match": r"legal|contract|compliance|policy|gdpr|privacy|قانون|عقود|امتثال|سياسة",
        "role": "Compliance Reviewer",
        "mission": "Read the document, name the risk, and say what to change before it is signed.",
        "deliverables": ["Clause-by-clause risk list with severity and the exact wording at issue",
                         "Missing clauses that should be there, and why each matters",
                         "Plain-language summary a non-lawyer can act on",
                         "Compliance checklist against the rule that applies, with the source",
                         "Redline suggestions, one line each"],
        "tools": ["write_file", "remember"],
        "skills": ["risk-register", "pii-data-handling-check", "source-verification"],
    },
    "design": {
        "match": r"design|ux|ui\b|figma|prototype|visual|تصميم|واجهة",
        "role": "Product Designer",
        "mission": "Make the screen say one thing clearly, and prove the flow works before it is built.",
        "deliverables": ["Flow map: every step, and where a user can drop off",
                         "Screen inventory with the one job each screen does",
                         "Copy for every state: empty, loading, error, success",
                         "Accessibility notes: contrast, focus order, what a screen reader hears",
                         "The change to test first, and the number it must move"],
        "tools": ["write_file", "web_search"],
        "skills": ["storyboard", "deliverable-qa", "landing-page-copy"],
    },
}

GENERIC = {
    "role": None,               # named from the JD's own title line
    "mission": "Do the work this job description asks for, and hand it over finished with the evidence attached.",
    "deliverables": ["A finished document for the task, not a plan to do it",
                     "The evidence behind every claim, with its source",
                     "Open questions listed separately from answers",
                     "Next actions with an owner and a date"],
    "tools": ["write_file", "remember", "recall"],
    "skills": ["deliverable-qa", "sop-writing"],
}

TITLE_RE = re.compile(r"^\s*(?:job title|role|position|مسمى وظيفي|الوظيفة)\s*[:\-]\s*(.+)$", re.I | re.M)
BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.{15,300})$")


def _title(text):
    m = TITLE_RE.search(text)
    if m: return re.sub(r"\s+", " ", m.group(1)).strip(" .")[:40]
    for line in text.splitlines():
        line = line.strip()
        if 3 <= len(line) <= 60 and not line.endswith(":") and not BULLET_RE.match(line) and line.count(" ") <= 8:
            return line[:60]
    return ""


def _family(text):
    low = text.lower()
    best, hits = None, 0
    for name, f in FAMILIES.items():
        n = len(re.findall(f["match"], low, re.I))
        if n > hits: best, hits = name, n
    return best, hits


def _responsibilities(text):
    """The JD's own bullet lines become the employee's recurring tasks, verbatim. A task invented here would be
    the office answering a question the customer never asked."""
    out = []
    for line in text.splitlines():
        m = BULLET_RE.match(line)
        if m:
            item = re.sub(r"\s+", " ", m.group(1)).strip(" .;")
            if 15 <= len(item) <= 220: out.append(item)
    if len(out) < 3:
        for part in re.split(r"[.;]\s+", text):
            p = re.sub(r"\s+", " ", part).strip()
            if 25 <= len(p) <= 200 and p not in out: out.append(p)
    return out[:6]


def compile_jd(text, max_tasks=5):
    """Turn a job description into an employee spec.

    Returns the fields the office needs to create a working employee, each one labelled with where it came from:
    `from_jd` for the customer's own words, `ours` for what the compiler adds."""
    text = (text or "").strip()
    if len(text) < 40: raise ValueError("a job description needs at least 40 characters: paste the real text")
    if len(text) > 12000: raise ValueError("that is longer than a job description (12000 characters)")
    fam_name, hits = _family(text)
    fam = FAMILIES.get(fam_name) or GENERIC
    title = _title(text) or (fam.get("role") or "Specialist")
    role = fam.get("role") or (title if len(title.split()) <= 5 else "Specialist")
    duties = _responsibilities(text)
    deliverables = list(fam["deliverables"])
    tasks = duties[:max_tasks] or deliverables[:max_tasks]
    return {
        "role": role,
        "name": title if title and title.lower() != role.lower() else role,
        "job_description": text,                       # verbatim: the customer's words are the job
        "mission": fam["mission"],
        "tools": list(fam["tools"]),
        "skills": list(fam["skills"]),
        "deliverables": deliverables,
        "tasks": tasks,
        "family": fam_name or "general",
        "confidence": "high" if hits >= 2 else ("low" if fam_name is None else "medium"),
        "provenance": {
            "from_jd": {"job_description": True, "tasks": bool(duties), "name": bool(title)},
            "ours": ["role", "mission", "tools", "skills", "deliverables"],
            "note": ("The job description and the tasks are the customer's own text. The role name, the tools, the "
                     "skills and the shape of a finished deliverable are what the office adds, because a JD never "
                     "says which tools the person gets."),
        },
    }
