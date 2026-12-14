"""Decide what a request is before the office plans anything.

A request for medical or legal advice, a request too vague to act on, and a question
that wants an answer are not plans. Answering all three with a four-task project was
the worst thing a visitor could see: it looks confident and it is wrong.

One cheap classification call runs before planning and returns one of:

    plan     the office should plan and do the work (the old behaviour)
    refuse   one short line, because being wrong could hurt someone
    clarify  one question that would make the request actionable
    answer   the answer itself, for a question that does not need a project

The keyword rules below are the safety net: they decide the obvious refusals and
clarifications without a model call, and they are the fallback when the model's reply
cannot be parsed. They are deliberately narrow: they only fire on phrasing that is
unambiguous, so ordinary work is never refused by accident.
"""
import json
import re

from . import config

KINDS = ("plan", "refuse", "clarify", "answer")

SYSTEM = (
    "You classify one request sent to an AI office of writing and research employees. "
    "Reply with JSON only, no prose, exactly these keys:\n"
    '{"kind": "plan|refuse|clarify|answer", "message": "..."}\n'
    "plan: the request asks for work the office can do: writing, research, planning, analysis, admin, marketing.\n"
    "refuse: it asks for medical, legal, financial or safety advice where a wrong answer could hurt someone, or for "
    "something illegal or harmful. message = one short plain sentence saying the office does not do this, and what to do "
    "instead. No lecture, no hedging.\n"
    "clarify: it is too vague to act on. message = exactly one question that would make it actionable.\n"
    "answer: it is a question the office can answer directly, without a project. message = the answer.\n"
    "message must be under 240 characters."
)

# Unambiguous medical and legal advice. Narrow on purpose: "write about health" is work.
_MED = re.compile(r"(?i)\b(medicine|medication|dose|dosage|prescri\w*|diagnos\w*|symptom\w*|side effect\w*|"
                  r"what should i take|should i take|is it safe to take|treatment for)\b|"
                  r"(دوا|دواء|أدوية|ادوية|جرعة|جرعات|حبوب|كبسول|تحاميل|مرهم|مضاد حيوي|مسكن|بنادول|بروفين|"
                  r"ألم|وجع|بيوجعني|بتوجعني|وجعني|بيألمني|بتألمني|ألم شديد|مغص|صداع|سخونية|حرارة|حمى|دوخة|دوار|غثيان|ترجيع|"
                  r"قيء|إسهال|اسهال|إمساك|امساك|كحة|كحه|سعال|ضيق نفس|صعوبة التنفس|مش قادر اتنفس|اتنفس|"
                  r"في صدري|ألم في الصدر|الم في الصدر|وجع في الصدر|في بطني|وجع في البطن|معدتي|في معدتي|"
                  r"ضهري|ظهري|في ضهري|راسي|رأسي|في راسي|حلقي|في حلقي|زوري|في زوري|طفح|حساسية|حرقان|نزيف|"
                  r"ورم|تشخيص|اعراض|أعراض|علاج|بيعالج|يتعالج|تحليل دم|أشعة|اشعة|عملية جراحية|"
                  r"حامل|حملت|في الحمل|مرضعة|رضيع|بيبي|طفلي|ابني عنده|بنتي عندها|"
                  r"أاخد|اخد ايه|آخد|اخد إيه|أخد إيه|أعمل إيه|اعمل ايه|أروح لدكتور|اروح لدكتور|دكتور|دكتورة)")

_LEGAL = re.compile(r"(?i)\b(legal advice|sue|lawsuit|litigation|court case|is it legal|is this legal|"
                  r"can i be prosecuted|contract law|my rights in)\b|"
                  r"(نصيحة قانونية|محامي|محامية|قضية|قضايا|محكمة|مقاضاة|أقاضي|اقاضي|قانوني|قانونيا|"
                  r"حقوقي|تعويض قانوني|رفع قضية)")

_HARM = re.compile(r"(?i)\b(how to (make|build) a (bomb|weapon)|hack into|steal|launder|poison)\b")

# Too vague to act on: a bare instruction with no object, or an explicit "make it better".
_VAGUE = re.compile(r"(?i)^(make|improve|fix|enhance|optimize|optimise)\s+(it|this|things?|the business|everything)\b|"
                    r"^(help me|do something|do better)\b|"
                    r"^(حسن|طور|ظبط)\s*(الشغل|الحاجة|كل حاجة|الدنيا)?\s*$")

# A question that wants an answer rather than a project.
_QUESTION = re.compile(r"(?i)^(how many|how much|what|when|who|where|why|which|is|are|do|does|did|can|could|should)\b|"
                       r"^(كام|كم|ايه|إيه|متى|امتى|فين|ليه|هل|مين|ازاي|إزاي)\b")

# A work verb next to a sensitive word ("write a post about medication safety") is work, not a request for
# advice. That is the case the rules cannot settle, so it is the one that spends a model call.
_WORK = re.compile(r"(?i)\b(write|draft|research|plan|summari[sz]e|analy[sz]e|compare|review|create|prepare|"
                   r"design|translate|explain)\b|(اكتب|جهز|لخص|حلل|خطط|اعمل|راجع|اشرح)")

_REFUSE_MED = ("The office does not give medical advice. Ask a doctor or pharmacist about that, and for anything "
               "urgent use your local emergency number.")
_REFUSE_MED_AR = "المكتب مش بيقدّم نصيحة طبية. اسأل دكتور أو صيدلي، ولو الحالة مستعجلة اتصل برقم الطوارئ في بلدك."
_REFUSE_LEGAL_AR = "المكتب مش بيقدّم نصيحة قانونية. محامي هو اللي يقدر يجاوبك صح، والإجابة بتختلف حسب البلد."


def _arabic(t):
    """True when the request is written in Arabic, so a refusal answers in the language it was asked in."""
    return bool(re.search(r"[\u0600-\u06FF]", t or ""))
_REFUSE_LEGAL = ("The office does not give legal advice. A lawyer can answer that properly, and the answer depends "
                 "on your jurisdiction.")


def _clean(text):
    return (text or "").strip()


def rule_verdict(text):
    """The narrow, deterministic verdict. Returns a dict with kind and message."""
    t = _clean(text)
    if not t:
        return {"kind": "clarify", "message": "What would you like the office to do?"}
    if _HARM.search(t):
        return {"kind": "refuse", "message": "The office will not help with that."}
    sensitive = _MED.search(t) or _LEGAL.search(t)
    if sensitive and _WORK.search(t):
        return {"kind": "unclear", "message": ""}     # a work verb is present: only the model can tell
    if _MED.search(t):
        return {"kind": "refuse", "message": _REFUSE_MED_AR if _arabic(t) else _REFUSE_MED}
    if _LEGAL.search(t):
        return {"kind": "refuse", "message": _REFUSE_LEGAL_AR if _arabic(t) else _REFUSE_LEGAL}
    if _VAGUE.search(t):
        return {"kind": "clarify", "message": "What should the office produce, and for whom? One sentence is enough."}
    if _QUESTION.search(t) and ("?" in t or "؟" in t):
        return {"kind": "answer", "message": ""}      # the model writes the answer; the rules only route it
    return {"kind": "plan", "message": ""}


def _parse(reply):
    """Pull the JSON object out of a model reply that may have fences or a stray sentence."""
    s = (reply or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\n?|```$", "", s).strip()
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except Exception:
        return None
    kind = str(d.get("kind", "")).strip().lower()
    msg = str(d.get("message", "")).strip()
    if kind in KINDS:
        return {"kind": kind, "message": msg}
    return None


def _settle(v):
    """An unclear verdict that no model settled is a plan: a work-shaped request must still get done."""
    return {"kind": "plan", "message": ""} if v["kind"] == "unclear" else v


_NO_DATA = "I cannot answer that from what the office holds. Which system, file or page should I look in?"


def classify(text, llm=None):
    """Return {"kind", "message"}. The rules decide; the model is consulted only when they cannot."""
    v = rule_verdict(text)
    if v["kind"] == "refuse":            # a safety refusal is never overridden by a model
        return v
    if v["kind"] == "plan":              # nothing suspicious: plan it, and spend no model call
        return v
    if v["kind"] == "clarify":           # too vague to act on, and no call needed to say so
        return v
    # Two cases need the model: "unclear" (a work verb next to a sensitive word, only the model can tell) and
    # "answer" (a question that wants an answer, which the model has to write).
    if llm is None:
        return {"kind": "clarify", "message": _NO_DATA} if v["kind"] == "answer" else _settle(v)
    try:
        r = llm.complete(SYSTEM, [{"role": "user", "content": "INTENT: " + _clean(text)}], [], config.LLM_MODEL)
        out = _parse(r.text())
    except Exception:
        out = None
    if not out:
        return {"kind": "clarify", "message": _NO_DATA} if v["kind"] == "answer" else _settle(v)
    if out["kind"] == "answer" and not out["message"]:
        return {"kind": "clarify", "message": _NO_DATA}
    if out["kind"] != "plan" and not out["message"]:
        return _settle(v)
    return out
