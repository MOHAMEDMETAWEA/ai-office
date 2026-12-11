"""Provider-agnostic LLM layer. AnthropicLLM talks to the Messages API over plain HTTPS (stdlib only)."""
import json, re, threading, time, urllib.error, urllib.request
from collections import deque
from dataclasses import dataclass, field
from typing import Callable
from . import config

class LLMError(Exception):
    def __init__(self, msg, fallback=False): super().__init__(msg); self.fallback = fallback   # fallback: another model may succeed

_sleep = time.sleep      # indirection so tests can skip retry back-off without patching time.sleep globally

@dataclass
class Block:
    type: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict = field(default_factory=dict)

@dataclass
class LLMResponse:
    blocks: list
    stop_reason: str            # end_turn | tool_use | pause_turn | max_tokens
    input_tokens: int
    output_tokens: int
    raw_content: list           # appended verbatim to the history

def text_resp(t, i=100, o=40):
    return LLMResponse([Block("text", text=t)], "end_turn", i, o, [{"type": "text", "text": t}])

def tool_resp(calls, i=100, o=40):
    """calls: list of (name, input). Several calls -> parallel tool use."""
    raw = [{"type": "tool_use", "id": f"tu_{n}_{k}", "name": n, "input": inp} for k, (n, inp) in enumerate(calls)]
    return LLMResponse([Block("tool_use", id=r["id"], name=r["name"], input=r["input"]) for r in raw], "tool_use", i, o, raw)

class AnthropicLLM:
    RETRY = (429, 500, 502, 503, 529)

    def complete(self, system, messages, tools, model, max_tokens=None):
        if not config.ANTHROPIC_API_KEY: raise LLMError("ANTHROPIC_API_KEY is not set")
        body = {"model": model, "max_tokens": max_tokens or config.MAX_OUTPUT_TOKENS, "system": system, "messages": messages}
        if tools: body["tools"] = tools
        req = urllib.request.Request(config.ANTHROPIC_BASE_URL.rstrip("/") + "/v1/messages", data=json.dumps(body).encode(),
              headers={"content-type": "application/json", "x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=120) as r: data = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf8", "replace")[:300]
                if e.code in self.RETRY and attempt < 3: _sleep(min(2 ** attempt, 8)); continue
                raise LLMError(f"HTTP {e.code}: {detail}")
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < 3: _sleep(min(2 ** attempt, 8)); continue
                raise LLMError(f"network error: {e}")
        c = data.get("content", [])
        blocks = [Block(b["type"], b.get("text", ""), b.get("id", ""), b.get("name", ""), b.get("input") or {}) for b in c]
        u = data.get("usage", {})
        return LLMResponse(blocks, data.get("stop_reason", "end_turn"), u.get("input_tokens", 0), u.get("output_tokens", 0), c)

# ---------------- OpenAI-compatible provider (OpenRouter, Groq, ...) ----------------
class _RateLimiter:
    """Sliding-window limiter shared by all threads (free tiers allow ~20 requests/minute)."""
    def __init__(self, per_min, clock=time.monotonic): self.n, self.t, self.lock, self.clock = per_min, deque(), threading.Lock(), clock
    def acquire(self):
        if self.n <= 0: return
        while True:
            with self.lock:
                now = self.clock()
                while self.t and now - self.t[0] >= 60: self.t.popleft()
                if len(self.t) < self.n: self.t.append(now); return
                wait = 60 - (now - self.t[0])
            _sleep(wait + 0.05)

_limiter = {"rpm": None, "obj": None}
_sticky = {"model": None}
_catalog = {"t": 0.0, "ids": []}
PREFER = ("gpt-oss", "llama-3.3", "qwen", "glm", "deepseek", "gemma")      # heuristic preference among free tool-capable models

def to_openai_messages(system, messages):
    out = [{"role": "system", "content": system}]
    for m in messages:
        c = m["content"]
        if m["role"] == "user":
            if isinstance(c, str): out.append({"role": "user", "content": c}); continue
            for b in c:
                if b["type"] == "tool_result":
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": b["content"] if isinstance(b["content"], str) else json.dumps(b["content"])})
                elif b["type"] == "text": out.append({"role": "user", "content": b["text"]})
        else:
            if isinstance(c, str): out.append({"role": "assistant", "content": c}); continue
            text = "".join(b.get("text", "") for b in c if b["type"] == "text")
            calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}} for b in c if b["type"] == "tool_use"]
            msg = {"role": "assistant", "content": text or ("" if not calls else None)}
            if calls: msg["tool_calls"] = calls
            out.append(msg)
    return out

def to_openai_tools(tools):
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
            for t in tools if "input_schema" in t]            # Anthropic server tools (web_search) have no equivalent here

def free_tool_models(base_url, ttl=3600):
    """Currently free models that advertise tool support, from the public catalogue (no key needed)."""
    if _catalog["ids"] and time.time() - _catalog["t"] < ttl: return _catalog["ids"]
    with urllib.request.urlopen(urllib.request.Request(base_url.rstrip("/") + "/models"), timeout=30) as r: data = json.loads(r.read()).get("data", [])
    def free(m):
        p = m.get("pricing") or {}
        return m["id"].endswith(":free") or (p and all(str(v) in ("0", "0.0") for k, v in p.items() if k in ("prompt", "completion")))
    ok = [m for m in data if free(m) and "tools" in (m.get("supported_parameters") or [])]
    rank = lambda m: (next((i for i, k in enumerate(PREFER) if k in m["id"]), len(PREFER)), -(m.get("context_length") or 0))
    ids = [m["id"] for m in sorted(ok, key=rank)]
    _catalog.update(t=time.time(), ids=ids); return ids

class OpenAICompatLLM:
    RETRY = (429, 500, 502, 503, 504)

    def _post(self, body):
        key = config.api_key()
        if not key: raise LLMError("OPENROUTER_API_KEY (or OPENAI_API_KEY) is not set")
        hdr = {"content-type": "application/json", "authorization": "Bearer " + key, "x-title": "AI Office", "http-referer": "http://localhost"}
        req = urllib.request.Request(config.OPENAI_BASE_URL.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(), headers=hdr)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=120) as r: return json.loads(r.read())
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf8", "replace")[:300]
                daily = e.code == 429 and "per-day" in detail      # daily cap: waiting a few seconds cannot help
                if e.code in self.RETRY and attempt < 3 and not daily: _sleep([3, 8, 15][attempt] if e.code == 429 else 2 ** attempt); continue
                hint = {401: "invalid API key", 402: "insufficient credits", 429: "rate limited (OpenRouter free tier: 50 requests/day, 20/minute)"}.get(e.code, "")
                raise LLMError(f"HTTP {e.code} {hint}: {detail}".replace("  ", " "), fallback=e.code in (404, 429, 502, 503) or (e.code == 400 and "tool" in detail.lower()))
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < 3: _sleep(2 ** attempt); continue
                raise LLMError(f"network error: {e}")

    def _candidates(self, model):
        if model != "auto-free": return [model]
        ids = free_tool_models(config.OPENAI_BASE_URL)[:4]
        if not ids: raise LLMError("no free tool-capable models found in the catalogue; set LLM_MODEL explicitly (python -m office.models)")
        if _sticky["model"] in ids: ids = [_sticky["model"]] + [i for i in ids if i != _sticky["model"]]
        return ids

    def complete(self, system, messages, tools, model, max_tokens=None):
        cands, last = self._candidates(model), None
        for i, m in enumerate(cands):
            try:
                r = self._once(m, system, messages, tools, max_tokens)
                if model == "auto-free": _sticky["model"] = m
                return r
            except LLMError as e:
                last = e
                if not (e.fallback and i < len(cands) - 1): raise
        raise last

    def _once(self, model, system, messages, tools, max_tokens):
        rpm = config.rpm_limit(model)
        if rpm > 0:
            if _limiter["rpm"] != rpm: _limiter.update(rpm=rpm, obj=_RateLimiter(rpm))
            _limiter["obj"].acquire()
        body = {"model": model, "max_tokens": max_tokens or config.MAX_OUTPUT_TOKENS, "messages": to_openai_messages(system, messages)}
        ot = to_openai_tools(tools or [])
        if ot: body["tools"] = ot                              # must be sent on every request
        d = self._post(body)
        if not d.get("choices"):
            e = d.get("error") or {}; raise LLMError(f"provider error: {e.get('message', d)}"[:300], fallback=True)
        ch = d["choices"][0]; msg = ch.get("message") or {}
        text = re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S).strip()
        raw, blocks = [], []
        if text: raw.append({"type": "text", "text": text}); blocks.append(Block("text", text=text))
        for n, c in enumerate(msg.get("tool_calls") or []):
            fn = c.get("function") or {}
            try: inp = json.loads(fn.get("arguments") or "{}")
            except ValueError: inp = {}
            if not isinstance(inp, dict): inp = {}
            cid = c.get("id") or f"call_{n}"
            raw.append({"type": "tool_use", "id": cid, "name": fn.get("name", ""), "input": inp}); blocks.append(Block("tool_use", id=cid, name=fn.get("name", ""), input=inp))
        if not raw: raw = [{"type": "text", "text": ""}]; blocks = [Block("text", text="")]
        has_calls = any(b.type == "tool_use" for b in blocks)
        stop = "tool_use" if has_calls else ("max_tokens" if ch.get("finish_reason") == "length" else "end_turn")
        u = d.get("usage") or {}
        return LLMResponse(blocks, stop, u.get("prompt_tokens", 0), u.get("completion_tokens", 0), raw)

class ScriptedLLM:
    """Test double: handler(system, messages) -> LLMResponse."""
    def __init__(self, handler: Callable): self.handler = handler; self.calls = []
    def complete(self, system, messages, tools, model, max_tokens=None):
        self.calls.append((system, messages)); return self.handler(system, messages)

def _first_text(messages):
    c = messages[-1]["content"] if messages[-1]["role"] == "user" and isinstance(messages[-1]["content"], str) else None
    for m in messages:
        if m["role"] == "user" and isinstance(m["content"], str): c = m["content"]
    return c or ""

class MockLLM:
    """Deterministic offline demo/test model. Role-aware, multi-step, tool-calling."""
    def complete(self, system, messages, tools, model, max_tokens=None):
        if config.MOCK_DELAY: time.sleep(config.MOCK_DELAY)
        prompt = next((m["content"] for m in reversed(messages) if m["role"] == "user" and isinstance(m["content"], str)), "")
        done = sum(1 for m in messages if m["role"] == "user" and isinstance(m["content"], list))
        role = system.split("Role: ", 1)[1].split("\n", 1)[0] if "Role: " in system else ""
        calls = self._calls(role, prompt)
        if done < len(calls): return tool_resp([calls[done]])
        return text_resp(self._text(role, prompt, done))

    def _calls(self, role, p):
        if role == "General Manager":
            if p.startswith("PLAN:"):
                if "hire" in p.lower():
                    return [("create_task", {"owner": "HR Manager", "title": "Hire a Social Media Manager",
                                             "description": "Draft a JD and request the new employee for CEO approval."})]
                if any(w in p.lower() for w in ("morning brief", "calendar", "inbox")):
                    return [("create_task", {"owner": "Executive Assistant", "title": "Prepare the morning brief", "description": "Today's calendar, emails needing a reply, suggested drafts."}),
                            ("create_task", {"owner": "Product Manager", "title": "Propose today's top 3 priorities", "description": "Rank by impact and deadline."})]
                return [("create_task", {"owner": "AI Researcher", "title": "Research the market", "description": "Find 3 recent facts. Cite sources with URLs."}),
                        ("create_task", {"owner": "Product Manager", "title": "Write the product brief", "description": "Problem, users, scope, acceptance criteria."}),
                        ("create_task", {"owner": "Copywriter", "title": "Draft headline options", "description": "Write 5 headlines and recommend one."}),
                        ("create_task", {"owner": "Video Editor", "title": "Storyboard a 15s video", "description": "5 shots with timing and voice-over."})]
            if p.startswith("MEETING_SUMMARY:"):
                return [("create_task", {"owner": "Copywriter", "title": "Follow up on meeting", "description": "Write the follow-up note."})]
        if role == "HR Manager" and "Hire" in p:
            return [("request_new_employee", {"name": "Dina", "role": "Social Media Manager",
                    "job_description": "Plan and write social posts, track engagement, propose improvements.",
                    "tools": ["load_skill", "remember"], "skills": ["copywriting-style"]})]
        if role == "Executive Assistant" and "brief" in p.lower():
            return [("calendar_list", {"start": "2000-01-01T00:00", "end": "2100-01-01T00:00"}), ("email_search", {"query": ""})]
        return []

    def _text(self, role, p, done):
        topic = _topic(p)
        if p.startswith("MEETING:"): return f"[mock] {role}: " + MEETING_VIEWS.get(role, "on {topic}, I would prioritise quality over speed and agree owners for each next step.").format(topic=topic)
        if role == "General Manager":
            if p.startswith("PLAN:"): return "Plan created."
            if p.startswith("REVIEW:"): return _gm_report(p)
            if p.startswith("MEETING_SUMMARY:"): return "Meeting summary: aligned on priorities; one follow-up task created."
            return "Hello CEO, tell me the goal and I will plan and assign it."
        if p.startswith("Overall goal:") or p.startswith("Task:"):
            fn = DELIVERABLES.get(role)
            if fn:
                fb = re.search(r"CEO feedback on your previous version[^\n]*\n(.+?)\n\n", p, re.S)
                note = f"\n\n## Revision\nApplied CEO feedback: _{fb.group(1).strip()[:200]}_\n" if fb else ""
                return MOCK_BANNER + fn(topic, _task_title(p)) + note
            return MOCK_BANNER + f"# {_task_title(p)}\n\nDone by {role} for: {topic}.\n\n- Scope understood\n- Work completed\n- Ready for review\n"
        return f"[mock] Hi, I'm your {role}. Give me a task or ask me anything about my work. (offline demo reply to: {p[:60]})"

MOCK_BANNER = "_Offline demo output (mock model). Content is illustrative, not real research or real model output._\n\n"

MEETING_VIEWS = {
 "General Manager": "for {topic}, I suggest one owner per deliverable and a review checkpoint before anything goes to the CEO.",
 "AI Researcher": "on {topic}, we should separate verified facts from assumptions and cite a source for every number.",
 "Copywriter": "on {topic}, the message must lead with one clear benefit; I can bring three headline variants.",
 "Video Editor": "on {topic}, a short vertical cut with the benefit in the first 3 seconds will perform best.",
 "Product Manager": "on {topic}, let's define the success metric first, then cut scope to what moves it.",
 "Ads Reviewer": "on {topic}, I would test two creatives against one audience before spending more.",
 "HR Manager": "on {topic}, we may need one more role; I can draft the job description for your approval.",
 "Executive Assistant": "on {topic}, I will block calendar time and prepare the follow-up note.",
 "Skills Lead": "on {topic}, we should capture the winning steps as a reusable skill.",
}

def _topic(p):
    m = re.match(r"MEETING(?:_SUMMARY)?: Topic: (.+)", p)
    if m: return m.group(1).strip()[:120]
    m = re.search(r"Overall goal: (.+)", p)
    if m: return m.group(1).strip()[:120]
    m = re.search(r'"""(.+?)"""', p, re.S)
    if m: return m.group(1).strip()[:120]
    m = re.search(r"Task: (.+)", p)
    return (m.group(1).strip() if m else p)[:120]

def _task_title(p):
    m = re.search(r"Task: (.+)", p)
    return (m.group(1).strip() if m else "Deliverable")[:120]

def _gm_report(p):
    rows = re.findall(r"^## (.+?) . (.+?) \[(\w+)\]", p, re.M)
    topic = _topic(p)
    done = sum(1 for r in rows if r[2] == "done")
    lines = "\n".join(f"- **{n}**: {t} ({st})" for n, t, st in rows) or "- (no tasks)"
    # Describe the work that was actually asked for, not a fixed coffee-campaign script.
    titles = [r[1] for r in rows]
    results = "\n".join(f"- {t}: {n}" for n, t in ((r[0], r[1]) for r in rows)) or "- (nothing yet)"
    return (f"# CEO report\n\n**Goal:** {topic}\n\n**Status:** {done}/{len(rows)} tasks completed.\n\n## Delivered\n{lines}\n\n"
            f"## What came back\n{results}\n\n## Decisions needed from you\n"
            "1. Read the deliverables and say what to change; open any card to revise it.\n"
            "2. Confirm anything that needs your approval before it leaves the office.\n\n"
            f"_Mock report generated offline for {len(titles)} task(s). No live model was called._")

def _research(t, title):
    return (f"# {title}\n\n**Topic:** {t}\n\n## Key findings\n1. Demand is growing and buyers compare at least three options before choosing. (illustrative)\n"
            "2. Price is rarely the first reason people switch; trust and convenience are. (illustrative)\n3. Short video and social proof drive the most first visits. (illustrative)\n\n"
            "## Competitor snapshot\n| Competitor | Strength | Gap |\n|---|---|---|\n| Brand A | Wide reach | Generic message |\n| Brand B | Low price | Weak reviews |\n| Brand C | Strong design | Slow delivery |\n\n"
            "## Sources\n- Example Source 1: https://example.com/a (placeholder)\n- Example Source 2: https://example.com/b (placeholder)\n\n## Confidence\nLow: mock data. Verify before use.\n")

def _copy(t, title):
    return (f"# {title}\n\n**For:** {t}\n\n## Headline options\n1. **Made for the moment you actually care about.** (benefit-led)\n2. **Less fuss. More of what matters.** (simplicity)\n"
            "3. **Try it once. Notice the difference.** (trial)\n4. **The better default, finally.** (positioning)\n5. **Your next favourite, ready today.** (urgency)\n\n"
            "## Recommended\nOption 1. It leads with a benefit and works on every channel.\n\n## Supporting copy\nShort body: One clear promise, one proof point, one call to action.\n\n**CTA:** Get started today\n")

def _video(t, title):
    return (f"# {title}\n\n**Concept:** 15-second vertical video for {t}\n\n| Shot | Time | Visual | Voice-over / text |\n|---|---|---|---|\n"
            "| 1 | 0-3s | Close-up of the product in use | Hook: \"Ever wish this was easier?\" |\n| 2 | 3-6s | Problem moment, quick cut | On-screen: the pain point |\n"
            "| 3 | 6-9s | Product solves it, smooth motion | \"Meet the better way.\" |\n| 4 | 9-12s | Happy customer reaction | Social proof line |\n| 5 | 12-15s | Logo and offer | CTA: Get started today |\n\n"
            "## Edit notes\n- Burn in captions, 80% watch muted.\n- Music: upbeat, royalty-free.\n- Export 9:16, 1080x1920.\n")

def _spec(t, title):
    return (f"# {title}\n\n## Problem\nPeople need a simple, trustworthy way to get value from: {t}.\n\n## Users\n- Primary: busy first-time buyers\n- Secondary: repeat customers\n\n"
            "## Scope (v1)\n- Landing page with one clear offer\n- Sign-up or purchase flow in under 2 minutes\n- Basic analytics\n\n## Out of scope\n- Loyalty program\n- Mobile app\n\n"
            "## Acceptance criteria\n- [ ] A new visitor can complete the main action in under 2 minutes\n- [ ] Page loads in under 2 seconds on mobile\n- [ ] Events are tracked for each step\n\n"
            "## Priorities\n| Item | Priority |\n|---|---|\n| Core flow | P0 |\n| Analytics | P1 |\n| Referral hook | P2 |\n\n## Risks\n- Unclear audience: validate with 5 interviews first\n")

def _ads(t, title):
    return (f"# {title}\n\n**Review for:** {t}\n\n## Findings (prioritised)\n1. **High:** the first line does not state the benefit.\n2. **Medium:** the call to action is too generic.\n3. **Low:** image crop cuts off the product.\n\n"
            "## Recommended test\nTwo creatives, one audience, equal budget, 3 days.\n\nNo performance numbers were provided, so none are claimed.\n")

def _assistant(t, title):
    return (f"# {title}\n\n**For:** {t}\n\n## Today\n- Calendar and inbox checked\n- Two replies drafted (waiting for your approval)\n\n## Next\n- Block 30 minutes tomorrow to review the results\n")

def _hr(t, title):
    return f"# {title}\n\nJob description drafted and sent to the CEO for approval. See the Approvals tab.\n"

DELIVERABLES = {"AI Researcher": _research, "Copywriter": _copy, "Video Editor": _video, "Product Manager": _spec,
                "Ads Reviewer": _ads, "Executive Assistant": _assistant, "HR Manager": _hr}

def get_llm():
    if config.LLM_PROVIDER == "mock": return MockLLM()
    return OpenAICompatLLM() if config.is_compat() else AnthropicLLM()
