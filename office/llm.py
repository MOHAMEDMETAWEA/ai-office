"""Provider-agnostic LLM layer. AnthropicLLM talks to the Messages API over plain HTTPS (stdlib only)."""
import json, re, threading, time, urllib.error, urllib.request
from collections import deque
from dataclasses import dataclass, field
from typing import Callable
from . import config

class LLMError(Exception):
    def __init__(self, msg, fallback=False, transient=False):
        super().__init__(msg); self.fallback = fallback   # fallback: another model may succeed
        # transient: the provider did not refuse the work, it failed to answer it (503, a dropped connection, a read
        # that timed out). A task that stops on one of these must come back in seconds, not at midnight: the next
        # attempt usually works, and a task that requeues to midnight is indistinguishable from a lost one.
        self.transient = transient

def _jitter(seconds):
    """A wait with a little spread, so every parked task does not wake at the same second."""
    import random
    return max(0.5, float(seconds) + random.uniform(0, max(0.5, float(seconds) / 2.0)))

_sleep = time.sleep      # indirection so tests can skip retry back-off without patching time.sleep globally

# What the provider itself says is left today, when it tells us. The office's own count (evals.calls_today) counts
# the calls THIS office made, while the provider's quota belongs to the API key and is shared by every office using
# it, so the two disagree the moment a second office runs. Showing only ours told a customer "50 of 50 calls left"
# while the provider had none left at all.
PROVIDER_CALLS_LEFT = None


def _set_provider_left(value):
    global PROVIDER_CALLS_LEFT
    if value is not None: PROVIDER_CALLS_LEFT = value


def _left_from(headers):
    try: return int(headers.get("x-ratelimit-remaining"))
    except (AttributeError, TypeError, ValueError): return None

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
    READ_TIMEOUT = 45        # the same short read timeout the compatible provider uses: one bad provider minute must
                             # not become the task's whole slice. It was read from this class but only defined on the
                             # other one, so every Anthropic call died on an AttributeError before it reached the wire.
    label = ""          # set when this provider stands in a router chain, which changes how retries are spent

    def complete(self, system, messages, tools, model, max_tokens=None):
        if not config.ANTHROPIC_API_KEY: raise LLMError("ANTHROPIC_API_KEY is not set")
        body = {"model": model, "max_tokens": max_tokens or config.MAX_OUTPUT_TOKENS, "system": system, "messages": messages}
        if tools: body["tools"] = tools
        req = urllib.request.Request(config.ANTHROPIC_BASE_URL.rstrip("/") + "/v1/messages", data=json.dumps(body).encode(),
              headers={"content-type": "application/json", "x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01"})
        # Behind a router a refusal means climb to the next provider, not wait - but a 503 or a read that times out is
        # the provider failing to answer, and one more attempt a few seconds later is usually enough. The read
        # timeout is short on purpose: a single 120-second wait held a whole task on 19 Dec and the goal stalled.
        attempts = 2 if self.label else 4
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(req, timeout=self.READ_TIMEOUT) as r: data = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf8", "replace")[:900]      # a 429's retry window sits past the first 300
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


def serving_model():
    """Which model is answering right now: the sticky free pick, or the configured one."""
    return _sticky.get("model") or config.LLM_MODEL
_catalog = {"t": 0.0, "ids": []}
PREFER = ("gpt-oss", "llama-3.3", "qwen", "glm", "deepseek", "gemma")      # heuristic preference among free tool-capable models

_served = {"model": None, "climbs": 0}


def served_model():
    """Which model answered the last call, and how many candidates were skipped to reach it.

    A run that succeeds on the fourth model is not the same event as one that succeeds on the first, and
    without this the page cannot tell them apart after the fact."""
    return dict(_served)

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
            calls = []
            for b in c:
                if b["type"] != "tool_use": continue
                call = {"id": b["id"], "type": "function",
                        "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}}
                # Whatever the provider put beside this call goes back with it. Gemini stamps every tool call with
                # a thought_signature and refuses the next request without it; a client that rebuilds the message
                # from the four fields it understands drops the field and cannot run a tool loop at all.
                if b.get("extra_content"): call["extra_content"] = b["extra_content"]
                calls.append(call)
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

_MODELS = {"t": 0, "ids": []}


def provider_models(label="groq", ttl=600):
    """Which models this deployment's key can actually use, from the provider's own list.

    A 404 model_not_found names the model it refused and nothing else, and the dashboard's env field is masked, so
    the operator could not tell a wrong model name from a dead key. This answers it in one call, for the owner only."""
    spec = PROVIDERS.get(label) or {}
    try: key, base = spec["key"](), spec["base"]()
    except Exception: return []
    if not (key and base): return []
    if _MODELS["ids"] and time.time() - _MODELS["t"] < ttl: return _MODELS["ids"]
    req = urllib.request.Request(base.rstrip("/") + "/models", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            ids = [m.get("id") for m in json.loads(r.read()).get("data", []) if m.get("id")]
    except urllib.error.HTTPError as e:
        # The status and the provider's own sentence, because an empty list cannot tell a wrong key from a key
        # with no models enabled, and that difference decides whether the fix is a new key or a new provider.
        try: detail = e.read().decode("utf8", "replace")[:200]
        except Exception: detail = ""
        print("model list failed:", e.code, detail, flush=True)
        return [f"HTTP {e.code}: {detail}"]
    except Exception as e:
        print("model list failed:", type(e).__name__, flush=True); return [f"{type(e).__name__}: {e}"]
    _MODELS.update(t=time.time(), ids=ids[:60]); return _MODELS["ids"]


class OpenAICompatLLM:
    RETRY = (429, 500, 502, 503, 504)
    READ_TIMEOUT = 45          # one provider's bad minute must not become the task's whole slice

    def __init__(self, base_url=None, key=None, model=None, label=""):
        """Any provider that speaks the OpenAI chat API - OpenRouter, Hugging Face, a local Ollama, a gateway.
        The three settings are per instance so several of them can stand behind one router."""
        self.base_url = (base_url or config.OPENAI_BASE_URL).rstrip("/")
        self.key = key if key is not None else config.api_key()
        self.model = model
        self.label = label

    def _post(self, body):
        key = self.key
        if not key and "127.0.0.1" not in self.base_url and "localhost" not in self.base_url:
            raise LLMError(f"{self.label or 'provider'}: no API key set")
        # A plain, honest User-Agent. Python-urllib's own signature is what Cloudflare turns away with error 1010 on
        # a provider's edge, which reached the office as an unexplained 403 on every call.
        hdr = {"content-type": "application/json", "x-title": "AI Office", "http-referer": "http://localhost",
               "user-agent": "ai-office/1.9 (+https://ai-office-zi0k.onrender.com)"}
        if key: hdr["authorization"] = "Bearer " + key
        req = urllib.request.Request(self.base_url + "/chat/completions", data=json.dumps(body).encode(), headers=hdr)
        attempts = 1 if self.label else 4      # behind a router, a refusal means try the next provider, not wait
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    _set_provider_left(_left_from(getattr(r, "headers", None)))      # the provider's own count, when it sends one
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf8", "replace")[:300]
                daily = e.code == 429 and "per-day" in detail      # daily cap: waiting a few seconds cannot help
                left = _left_from(getattr(e, "headers", None))
                _set_provider_left(left if left is not None else (0 if daily else None))
                if e.code in self.RETRY and attempt < attempts - 1 and not daily:
                    # A 429 is a counter: asking again seconds later gets the same answer, so it moves on with a short
                    # pause. A 5xx is the provider having a bad moment, and one jittered retry here is cheaper than
                    # another whole round of the chain. Jitter keeps parked tasks from waking on the same second.
                    _sleep(_jitter(3 if e.code == 429 else 1.5 + attempt * 2)); continue
                # The hint used to name OpenRouter's own free tier for every provider: a gemini refusal read
                # "OpenRouter free tier: 50 requests/day" in the log, which is a false statement about a different
                # company. The provider's name is here; its pricing is not ours to quote.
                # The hint used to name OpenRouter's free tier for every provider: a gemini refusal read
                # "OpenRouter free tier: 50 requests/day" in the log, which is a false statement about a different
                # company. Only the provider that actually publishes that number gets it quoted.
                who = (self.label or "").strip() or "the provider"
                is_openrouter = "openrouter" in ((self.label or "") + " " + (self.base_url or "")).lower()
                limited = (f"rate limited (OpenRouter free tier: 50 requests/day, 20/minute)"
                           if is_openrouter else f"rate limited by {who}")
                hint = {401: "invalid API key", 402: "insufficient credits", 429: limited}.get(e.code, "")
                # fallback: another provider may still answer. A 403 from one provider's edge (Cloudflare 1010 on
                # a datacenter IP, a blocked client signature) or a dead key is that provider's problem, not the
                # office's: the router must climb to the next one exactly as it does on a 429. Only a request the
                # provider itself judged malformed stays with this provider.
                # 413 belongs here: it is the provider saying this one request is bigger than what it will take, and
                # another provider with a larger ceiling answers it. Leaving it out ended the whole run on a request
                # the next provider would have served.
                # A 400 is not automatically this office's fault. OpenRouter passes an upstream's failure through with
                # its own 400: on 20 Dec every task of a goal died on "Provider returned error ... DEGRADED function
                # cannot be invoked" from the Nvidia backend, and the chain stopped instead of climbing to a leg that
                # would have answered. The words that mean "not about your request" are the ones to climb on.
                upstream_400 = any(w in detail.lower() for w in ("provider returned error", "degraded function",
                                                                 "cannot be invoked", "upstream"))
                fallback = e.code in (401, 402, 403, 404, 408, 409, 413, 425, 429, 500, 502, 503, 504) or \
                    (e.code == 400 and ("tool" in detail.lower() or upstream_400))
                raise LLMError(f"HTTP {e.code} {hint}: {detail}".replace("  ", " "), fallback=fallback,
                               transient=e.code in (500, 502, 503, 504))
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < attempts - 1: _sleep(_jitter(2 + attempt)); continue
                raise LLMError(f"network error: {e}", fallback=True, transient=True)

    def _candidates(self, model):
        # A provider's own model setting may be an ordered list, the same way LLM_MODEL is: on 19 Dec the Gemini key
        # was on 3.8-flash, whose free tier is 20 requests a day, while 3.5-flash-lite on the same key gives 500.
        # Naming both, lite first, means the office uses the bigger allowance and still answers when the smaller one
        # is exhausted - and a wrong name falls through to the next instead of failing the leg.
        if self.model: return [m.strip() for m in str(self.model).split(",") if m.strip()]
        # LLM_MODEL may be an ordered list, and the caller already moves to the next candidate when one answers 429
        # with fallback set. Every free model is rate-limited at its upstream at some hour, and a planning call that
        # dies because one provider is busy is not a product: the list is the whole mechanism.
        if model and model != "auto-free":
            return [m.strip() for m in model.split(",") if m.strip()]
        ids = free_tool_models(config.OPENAI_BASE_URL)[:8]   # more free models in the list: a per-model limit or a busy upstream is skipped by asking the next one, so one model running dry does not end the office's day.
        if not ids: raise LLMError("no free tool-capable models found in the catalogue; set LLM_MODEL explicitly (python -m office.models)")
        if _sticky["model"] in ids: ids = [_sticky["model"]] + [i for i in ids if i != _sticky["model"]]
        return ids

    def complete(self, system, messages, tools, model, max_tokens=None):
        _note_phase_call()
        cands, last = self._candidates(model), None
        for i, m in enumerate(cands):
            try:
                r = self._once(m, system, messages, tools, max_tokens)
                if model == "auto-free": _sticky["model"] = m
                _served.update(model=m, climbs=i)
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
            call_block = {"type": "tool_use", "id": cid, "name": fn.get("name", ""), "input": inp}
            # The provider's own field, kept rather than dropped: Gemini's thought_signature arrives here and is
            # the only thing that lets the next turn of a tool loop be accepted. It is written back by
            # to_openai_messages; nothing else in the office reads it.
            if c.get("extra_content"): call_block["extra_content"] = c["extra_content"]
            raw.append(call_block); blocks.append(Block("tool_use", id=cid, name=fn.get("name", ""), input=inp))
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
        # The planner is one call that answers with JSON, not a tool loop. This stand-in kept answering with
        # create_task tool calls after the product changed to a JSON plan, so every goal in every test planned
        # nothing and failed - a stale fixture that read exactly like a broken product.
        if prompt.startswith("PLAN:") and '"tasks"' in prompt:
            # Judge the goal itself, not the roster: the roster lists the Executive Assistant's tools, and the word
            # "calendar" in it used to switch the stand-in to the morning-brief plan for any goal at all.
            m = re.search(r"<<<(.*?)>>>", prompt, re.S)
            goal = m.group(1) if m else prompt
            tasks = [{"owner": a.get("owner"), "title": a.get("title"), "description": a.get("description")}
                     for n, a in self._calls("General Manager", "PLAN: " + goal) if n == "create_task"]
            return text_resp(json.dumps({"tasks": tasks}))
        # Every employee proves the work with a file: the product marks a task done only when one exists, so the
        # stand-in has to write one for every role, not only for the roles with no scripted calls.
        if "Task:" in prompt and not any("write_file" in str(m.get("content")) for m in messages
                                         if m.get("role") == "assistant"):
            return tool_resp([("write_file", {"name": "deliverable.md", "content": self._text(role, prompt, done)})])
        if done < len(calls): return tool_resp([calls[done]])
        if not calls and done == 0 and "Task:" in prompt:
            # A real employee proves the work with a file. The stand-in does the same, so the evidence gate is
            # exercised by every test instead of being stepped around by the mock.
            return tool_resp([("write_file", {"name": "deliverable.md", "content": self._text(role, prompt, done)})])
        return text_resp(self._text(role, prompt, done))

    def _calls(self, role, p):
        if p.startswith("INTENT:"): return []      # classification, not planning
        if role == "General Manager":
            if p.startswith("PLAN:"):
                if "hire" in p.lower():
                    return [("create_task", {"owner": "HR Manager", "title": "Hire a Social Media Manager",
                                             "description": "Draft a JD and request the new employee for CEO approval."})]
                if "okr" in p.lower():
                    return [("create_task", {"owner": "Product Manager", "title": "Draft Q1 objectives and key results", "description": "Three objectives, three measurable key results each, with the metric and the target."}),
                            ("create_task", {"owner": "AI Researcher", "title": "Research benchmarks for the targets", "description": "What comparable shops achieve. Cite sources; separate confirmed facts from assumptions."})]
                if "social post" in p.lower():
                    return [("create_task", {"owner": "Copywriter", "title": "Write a month of social posts", "description": "Four weeks, platform per post, one hook and one CTA each."}),
                            ("create_task", {"owner": "Video Editor", "title": "Plan two short videos for the month", "description": "Two 15-second vertical scripts with a shot list."})]
                if "competitor" in p.lower():
                    return [("create_task", {"owner": "AI Researcher", "title": "Write a competitor analysis", "description": "Three competitors, strengths, gaps and what to do about it. Cite sources."}),
                            ("create_task", {"owner": "Product Manager", "title": "Turn the analysis into product scope", "description": "Scope, out of scope and acceptance criteria for the next release."})]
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
            # The task asks for a JD and a hire request, and a task without a file the owner can open is unproven.
            # So the stand-in drafts the JD first, exactly as a real HR employee would.
            return [("write_file", {"name": "job-description.md", "content": "**Job description - Social Media Manager**\n\nPlan and write social posts, track engagement, propose improvements."}),
                    ("request_new_employee", {"name": "Dina", "role": "Social Media Manager",
                    "job_description": "Plan and write social posts, track engagement, propose improvements.",
                    "tools": ["load_skill", "remember"], "skills": ["copywriting-style"]})]
        if role == "Executive Assistant" and "brief" in p.lower():
            return [("calendar_list", {"start": "2000-01-01T00:00", "end": "2100-01-01T00:00"}), ("email_search", {"query": ""})]
        return []

    def _text(self, role, p, done):
        if p.startswith("INTENT:"):
            from . import intent
            v = intent.rule_verdict(p[len("INTENT:"):])
            if v["kind"] == "unclear": v = {"kind": "plan", "message": ""}
            return json.dumps(v)
        topic = _topic(p)
        if p.startswith("MEETING:"): return f"[mock] {role}: " + MEETING_VIEWS.get(role, "on {topic}, I would prioritise quality over speed and agree owners for each next step.").format(topic=topic)
        if role == "General Manager":
            if p.startswith("PLAN:"): return "Plan created."
            if p.startswith("REVIEW:"): return _gm_report(p)
            if p.startswith("MEETING_SUMMARY:"): return "Meeting summary: aligned on priorities; one follow-up task created."
            return "Hello CEO, tell me the goal and I will plan and assign it."
        if p.startswith("Overall goal:") or p.startswith("Task:"):
            title = _task_title(p)
            fb = re.search(r"CEO feedback on your previous version[^\n]*\n(.+?)\n\n", p, re.S)
            note = f"\n\n## Revision\nApplied CEO feedback: _{fb.group(1).strip()[:200]}_\n" if fb else ""
            return MOCK_BANNER + task_doc(title, topic, role) + note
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

def _priorities(t, title, role):
    body = (f"# {title}\n\n**For:** {t}\n\n## The three priorities\n"
            "1. **Fix the thing customers already complain about.** It is the cheapest win and it stops the bleeding.\n"
            "2. **Finish the one offer that is closest to selling.** Half-built options earn nothing.\n"
            "3. **Set up one number to watch daily.** Without it, the next three weeks are guesswork.\n\n"
            "## Why this order\n- The first two are reversible and cost no money.\n- The third makes everything after it measurable.\n\n"
            "## Next step\n- Put each priority on the task board with one owner and a date.\n")
    if role == "Product Manager":
        body += ("\n## Scope\n- This week covers the three priorities above and nothing else.\n\n"
                 "## Acceptance criteria\n- [ ] Each priority has one owner and a date\n"
                 "- [ ] The first priority is finished before the second starts\n"
                 "- [ ] The daily number is visible somewhere the team checks\n")
    return body

def _brief(t, title):
    return (f"# {title}\n\n**For:** {t}\n\n## Calendar today\n- Checked the calendar for today; the events that need preparation are listed in the Calendar tab.\n\n"
            "## Inbox\n- Two messages need a reply. Drafts are ready and waiting in Approvals; nothing was sent.\n\n"
            "## Suggested order of the day\n1. Clear the two replies first; they unblock other people.\n"
            "2. Then the one task that needs a clear head.\n3. Leave admin for after lunch.\n\n"
            "_Mock output: the calendar and inbox are the local demo files, not a real mailbox._\n")

def _followup(t, title):
    return (f"# {title}\n\n**Meeting:** {t}\n\n## What was agreed\n- One owner per deliverable, and a review checkpoint before anything goes to the CEO.\n\n"
            "## Next steps\n1. Each owner confirms their date.\n2. The follow-up note goes out after approval.\n3. Review at the next checkpoint.\n\n"
            "## Open questions\n- Who signs off on the budget, and by when?\n")

def _competitors(t, title):
    return (f"# {title}\n\n**Topic:** {t}\n\n## Snapshot\n| Competitor | Strength | Gap |\n|---|---|---|\n"
            "| Brand A | Wide reach | Generic message |\n| Brand B | Low price | Weak reviews |\n| Brand C | Strong design | Slow delivery |\n\n"
            "## What it means for us\n- Compete on trust and speed, not on price.\n- The generic message of Brand A is the opening.\n\n"
            "## Sources\n- Example Source 1: https://example.com/a (placeholder)\n\n## Confidence\nUnverified: mock data. Confirm each row before using it.\n")

def _okr(t, title):
    return (f"# {title}\n\n**For:** {t}\n\n## Objective 1: Make the shop easy to buy from\n"
            "- KR1: checkout completes in under 2 minutes for 90% of buyers\n- KR2: cart abandonment below 60%\n- KR3: zero payment failures reported\n\n"
            "## Objective 2: Build a repeat audience\n- KR1: 500 email subscribers\n- KR2: 20% of orders from returning buyers\n- KR3: one post per week published\n\n"
            "## Objective 3: Know the numbers\n- KR1: a daily dashboard exists and is checked\n- KR2: cost per order known within 5%\n- KR3: monthly review done on time\n\n"
            "_Mock output: targets are illustrative; set them from your own baseline._\n")

def _social(t, title):
    return (f"# {title}\n\n**For:** {t}\n\n## Week 1\n1. **Instagram:** the problem, in one sentence. CTA: save this.\n"
            "2. **TikTok:** 15 seconds of the product in use. CTA: follow.\n3. **LinkedIn:** the story behind the change. CTA: comment.\n\n"
            "## Week 2\n1. **Instagram:** a customer question answered. CTA: ask yours.\n2. **TikTok:** before and after. CTA: try it.\n3. **LinkedIn:** one lesson from the week. CTA: share.\n\n"
            "## Recommendation\nStart with the TikTok cut; short video reaches new people fastest.\n")

def _placeholder(t, title, role):
    return (f"# {title}\n\n**For:** {t}\n\n> **Demo output only.** The scripted mock model has no real work for this task, "
            f"so this card is deliberately short instead of showing an unrelated document. Run the same goal with a real model "
            f"to see what the {role} would actually produce.\n\n"
            f"## What this task asked for\n{title}, for: {t}\n\n"
            f"## What a real run would produce\nA finished document with its own structure, checked against this task's acceptance criteria.\n")

# Longest, most specific needles first: "product brief" must win over "brief".
INTENTS = [("priorit", "priorities"), ("morning brief", "brief"), ("product brief", "spec"), ("spec", "spec"),
           ("follow", "followup"), ("competitor", "competitors"), ("okr", "okr"), ("social post", "social"),
           ("headline", "copy"), ("copy", "copy"), ("storyboard", "video"), ("video", "video"),
           ("research", "research"), ("market", "research"), ("hire", "hr"), ("job description", "hr"),
           ("review", "ads"), ("brief", "brief")]

def task_doc(title, topic, role):
    """The mock document is chosen by the TASK TITLE, not by the role, so a card never answers a different question."""
    t = (title or "").lower()
    for needle, kind in INTENTS:
        if needle in t: break
    else: kind = "placeholder"
    if kind == "priorities": return _priorities(topic, title, role)
    if kind == "brief": return _brief(topic, title)
    if kind == "followup": return _followup(topic, title)
    if kind == "competitors": return _competitors(topic, title)
    if kind == "okr": return _okr(topic, title)
    if kind == "social": return _social(topic, title)
    if kind == "copy": return _copy(topic, title)
    if kind == "video": return _video(topic, title)
    if kind == "research": return _research(topic, title)
    if kind == "spec": return _spec(topic, title)
    if kind == "hr": return _hr(topic, title)
    if kind == "ads": return _ads(topic, title)
    return _placeholder(topic, title, role)

DELIVERABLES = {"AI Researcher": _research, "Copywriter": _copy, "Video Editor": _video, "Product Manager": _spec,
                "Ads Reviewer": _ads, "Executive Assistant": _assistant, "HR Manager": _hr}

# A provider that has failed every call in a row is not capacity, it is a delay on every request: gemini answered
# 400 on every single call (a tool-call shape we build wrong for it) and sat in the chain as if it were working.
# Three failures in a row takes a provider out of the chain for ten minutes; one success puts it back.
# Every call the chain makes, by what it produced. Sixty-eight calls per completed task while a goal needs about
# ten is not orchestration cost, it is the chain retrying refusals: without this count nobody could say what share
# of the budget was work and what share was a provider saying no.
_CALLS_BY_OUTCOME = {}
_CALLS_LOCK = threading.Lock()


def _note_call(outcome):
    with _CALLS_LOCK:
        _CALLS_BY_OUTCOME[outcome] = _CALLS_BY_OUTCOME.get(outcome, 0) + 1


def calls_by_outcome():
    """How many calls produced an answer, and how many were a refusal or a skip."""
    with _CALLS_LOCK:
        return dict(_CALLS_BY_OUTCOME)


# Only a window the provider names as a day closes a leg for the day. Google answers a per-MINUTE burst with
# "You exceeded your current quota, please check your plan and billing details" - the same sentence it uses for a
# daily one - so that wording proves nothing on its own. On 19 Dec it closed two healthy Gemini legs and made a
# five-a-minute limit look like a wall at thirteen calls.
_DAY_WINDOW = re.compile(r"per[ -]?day|per-day|\bdaily\b|\btpd\b|tokens per day|requests per day")
# The structured detail is the fact, the sentence is not. Google's 429 body names the limit it refused on
# ("GenerateRequestsPerDayPerProjectPerModel-FreeTier" or "...PerMinute...") inside ErrorInfo/QuotaFailure, while
# "You exceeded your current quota, please check your plan and billing details" is the same sentence for a minute
# and for a day. So the named limit decides; prose decides only when the error carries no named limit at all.
_QUOTA_FIELD = re.compile(r'"(?:quota_?id|quota_?limit|quota_?metric|limit_?name)"\s*:\s*"([^"]{0,240})"', re.I)
_DAY_LIMIT = re.compile(r"per[ _-]?day|perday|daily|_day|\bday\b", re.I)


def quota_limits(text):
    """Every limit the provider's structured error detail names, in order. Empty when it names none."""
    return [m.group(1) for m in _QUOTA_FIELD.finditer(str(text or ""))]


_RETRY_HINT = re.compile(r"retrydelay\"?\s*:\s*\"?(\d+(?:\.\d+)?)s|retry in (\d+(?:\.\d+)?)s|try again in (\d+(?:\.\d+)?)s", re.I)

def retry_hint(text):
    """The seconds the provider itself asked for, or None.

    A 429 that names a retry window is a rate limit: the same request a minute later is served. Closing that
    provider for the day is a self-inflicted outage, and it is the difference between a slow office and a dead
    one."""
    m = _RETRY_HINT.search(str(text or ""))
    if not m: return None
    for g in m.groups():
        if g:
            try: return float(g)
            except ValueError: return None
    return None


def day_window(text):
    """True only when the provider's own words name a day as the window it refused on.

    A refusal is a statement about a window, and the window decides the response. "Please try again in 21.5s" is a
    queue: the provider is busy for a minute, and closing it until midnight throws away every call it had left.
    "tokens per day (TPD)" is a quota: waiting inside the same day cannot fix it, so it is closed and the chain
    climbs. The two are told apart by what the provider wrote, never by the status code, because both arrive as 429.

    When the body carries a structured limit (quotaId/quotaLimit/quotaMetric), that field decides: a limit named as
    per-day closes the day, a per-minute one is a queue. The sentence alone decides only when no limit is named,
    because Google writes the same sentence for a minute and for a day."""
    t = str(text or "")
    named = quota_limits(t)
    if named:
        # A per-day limit is the one a wait inside the day cannot fix; a per-minute one is a queue, and the answer
        # to it is the provider's own retry hint, not a closed leg.
        return any(_DAY_LIMIT.search(n) for n in named)
    return bool(_DAY_WINDOW.search(t.lower()))


_HEALTH = {}
_HEALTH_LOCK = threading.Lock()
FAILS_BEFORE_OUT = 3
OUT_FOR_SECONDS = 600


def _health_ok(label):
    with _HEALTH_LOCK:
        _HEALTH[label] = {"fails": 0, "until": 0}


def _health_failed(label):
    with _HEALTH_LOCK:
        h = _HEALTH.setdefault(label, {"fails": 0, "until": 0})
        h["fails"] += 1
        if h["fails"] >= FAILS_BEFORE_OUT: h["until"] = time.time() + OUT_FOR_SECONDS


def _health_out(label):
    with _HEALTH_LOCK:
        h = _HEALTH.get(label) or {}
        return h.get("until", 0) > time.time()


def provider_health():
    """What the chain knows about each provider right now: consecutive failures and whether it is out."""
    with _HEALTH_LOCK:
        now = time.time()
        return {k: {"fails": v.get("fails", 0), "out": v.get("until", 0) > now,
                    "back_in": max(0, int(v.get("until", 0) - now))} for k, v in _HEALTH.items()}


class RouterLLM:
    """Several providers behind one door.

    The first one that answers takes the work. A provider that is out of quota, rate limited or down is skipped and
    the next takes over, so the person using the office never sees a provider's name or hears that a quota ran out.
    Only when every provider has failed does the run stop, and even then the message says the work resumes, not that
    the customer has used something up."""

    def __init__(self, providers):
        self.providers = [(label, p) for label, p in providers if p is not None]

    @staticmethod
    def request_tokens(system, messages, tools):
        """A rough size for the request, before it is sent. Three characters per token is deliberately pessimistic
        for Arabic and English mixed text, because the cost of guessing low is a refused call, not a slow one."""
        size = len(str(system or "")) + len(json.dumps(tools or [], ensure_ascii=False))
        for m in messages:
            size += len(str(m.get("content") or ""))
        return int(size / 3)

    def _order(self, system, messages, tools):
        """Big requests go to the providers that accept them first; small ones keep the fast free key in front."""
        est = self.request_tokens(system, messages, tools)
        if not tools:
            # A request that needs no tools (planning, classification) can be answered by any provider, so it goes
            # where there is the most left: the leg that can answer a tool call is the scarce one, and a plan that
            # spends it leaves the tasks it just created with nothing to run on.
            def headroom(lp):
                label = lp[0]
                cap = PROVIDERS.get(label, {}).get("daily", lambda: 0)()
                if not cap: return 1.0
                if exhausted(label) or spent(label) >= cap: return -1.0
                return (cap - spent(label)) / float(cap)
            return sorted(self.providers, key=headroom, reverse=True)
        if est <= config.LARGE_REQUEST_TOKENS:
            return self.providers
        big = [lp for lp in self.providers if lp[0] in config.LARGE_REQUEST_PROVIDERS]
        small = [lp for lp in self.providers if lp[0] not in config.LARGE_REQUEST_PROVIDERS]
        return big + small

    def complete(self, system, messages, tools, model=None, max_tokens=None):
        if not self.providers: raise LLMError("no model provider is configured", fallback=False)
        _note_phase_call()          # one request, whatever the chain does behind it
        failures = []
        busy = []                       # providers that said "not now" rather than "not ever"
        transient = False               # a provider failed to answer, rather than refusing the work
        for label, p in self._order(system, messages, tools):
            if tools and PROVIDERS.get(label, {}).get("tools", True) is False:
                # A provider that refuses every tool call is not capacity for a tool-calling request: asking it
                # spends a round trip to collect a 400 that the next provider would have answered.
                failures.append(f"{label}: cannot answer a tool call (scoped to plain completions)")
                _note_call("skipped_no_tools")
                continue
            if _health_out(label):
                failures.append(f"{label}: out after repeated failures"); _note_call("skipped_out")
                continue
            cap = PROVIDERS.get(label, {}).get("daily", lambda: 0)()
            asked = getattr(p, "model", None) or model
            closed = exhausted(label, asked)
            if closed or (cap and spent(label) >= cap):
                why = (closed or {}).get("reason", "our counter")
                failures.append(f"{label}: closed for today ({why})"); _note_call("skipped_exhausted")
                continue
            try:
                r = p.complete(system, messages, tools, getattr(p, "model", None) or model, max_tokens)
                charge(label); _health_ok(label); _note_call("productive")
                return r
            except LLMError as e:
                msg = str(e); low = msg.lower()
                failures.append(f"{label}: {msg}")
                transient = transient or bool(getattr(e, "transient", False))
                with LAST_ERRORS_LOCK:            # every refusal, even when the next provider then answers
                    PROVIDER_ERRORS.append({"ts": int(time.time()), "provider": label, "error": msg[:300]})
                    del PROVIDER_ERRORS[:-20]
                _persist_refusal(label, "refused", msg)
                if "402" in msg:
                    exhaust(label, "provider 402", msg, model=asked)
                elif day_window(msg):
                    # Only the provider's own words about a day close it for the day. A per-minute refusal is a
                    # queue: on 19 Dec a tokens-per-minute 429 closed groq with 963 of its 1000 calls unspent, and
                    # the office spent the rest of the morning with one leg.
                    exhaust(label, "provider daily limit", msg, model=asked)
                elif "429" in msg or "rate limit" in low:
                    wait = retry_hint(msg)
                    if wait:
                        # The provider told us how long to wait. That is the park time, and nothing is closed: five
                        # refusals in a row with no answer between them is the only thing that closes a leg.
                        _persist_refusal(label, "rate limited", msg)
                        if failures: failures[-1] += f" | try again in {wait:.0f}s"
                        # Nothing is closed here. A rate limit is the provider asking for a pause, and the chain's own
                        # health window already stops asking a leg that keeps refusing: it is out for ten minutes, not
                        # for the day. Only the provider's own words about a day close it (see day_window).
                    # A 429 is a signal to move on, not a reason to wait in front of the next provider. The old
                    # code slept twenty seconds here and asked the same provider again before trying anyone else,
                    # so one busy provider held up the whole chain while three others sat idle. The provider is
                    # remembered as busy and asked once more at the end, only if nobody else could answer.
                    busy.append((label, p)); _note_call("rate_limited")
                    _health_failed(label)
                if not getattr(e, "fallback", True): raise
            except Exception as e:                     # a provider's bug is not this office's outage
                _health_failed(label); _note_call("refused")
                failures.append(f"{label}: {type(e).__name__}: {e}"[:300])
                # Kept as well: a refusal that arrives as anything other than an LLMError used to leave the
                # operator log empty, which is how a whole day of failures was attributed to the wrong provider.
                with LAST_ERRORS_LOCK:
                    PROVIDER_ERRORS.append({"ts": int(time.time()), "provider": label,
                                            "error": f"{type(e).__name__}: {e}"[:300]})
                    del PROVIDER_ERRORS[:-20]
        # A 429 is not asked again inside the same call. A free tier's refusal is a counter, not a queue: the same
        # provider asked again two seconds later answers the same thing, and that second attempt is exactly the
        # waste that made nine calls do the work of one. The provider is marked busy for this call and the task
        # above parks with a resume time instead of grinding.
        if busy:
            _note_call("gave_up_on_busy")
        # The provider's own wording stays in the operator's log: a customer must never be told a quota ran out.
        # It is also kept in memory, because a frozen log stream left the operator with no way to tell a bad key
        # from a full quota from a dead route, and "the office is busy" was the only thing anyone could read.
        with LAST_ERRORS_LOCK:
            LAST_ERRORS.append({"ts": int(time.time()), "failures": failures[-4:]})
            del LAST_ERRORS[:-10]
        print("every provider failed: " + "; ".join(failures)[:400], flush=True)
        # The flag travels with the error: a task that stopped because a provider failed to answer comes back in
        # seconds, while one that stopped because every provider was closed for the day waits for the reset. The
        # caller cannot read that difference from the message, because the message is the same for both.
        raise LLMError("the model is busy right now: every provider in the chain refused this request",
                       fallback=False, transient=transient)


# Free tiers that can stand behind the router. Each speaks the OpenAI chat API, so adding one is a key in the
# environment and a line here - no new client, no new code path. "daily" is what that provider gives away per day;
# the router counts what it has spent and moves on before a provider has to refuse.
PROVIDERS = {
    "openrouter": {"base": lambda: config.OPENAI_BASE_URL, "key": lambda: config.OPENROUTER_API_KEY or config.OPENAI_API_KEY,
                   "model": lambda: None, "daily": lambda: config.DAILY_OPENROUTER},
    "groq": {"base": lambda: config.GROQ_BASE_URL, "key": lambda: config.GROQ_API_KEY,
             "model": lambda: config.GROQ_MODEL, "daily": lambda: config.DAILY_GROQ},
    "cerebras": {"base": lambda: config.CEREBRAS_BASE_URL, "key": lambda: config.CEREBRAS_API_KEY,
                 "model": lambda: config.CEREBRAS_MODEL, "daily": lambda: config.DAILY_CEREBRAS},
    # Gemini refused every tool call on 19 Dec: "Function call is missing a thought_signature in functionCall
    # parts" (HTTP 400). The signature is not a field of the call - it arrives beside it, in the response's
    # extra_content, and has to be sent back with the assistant message. The client dropped it, so this provider
    # was scoped out of tool calls and the office was left with one leg that could answer one. It is kept on the
    # raw block now and written back in to_openai_messages, so the second leg can serve the agent loop.
    "gemini": {"base": lambda: config.GEMINI_BASE_URL, "key": lambda: config.GEMINI_API_KEY,
               "model": lambda: config.GEMINI_MODEL, "daily": lambda: config.DAILY_GEMINI},
    # The same key, the same project, a different model - and on the free tier that is a different allowance: Google
    # gives 3.8-flash 20 requests a day and 3.5-flash-lite 500, counted per project per model. It is a second leg,
    # not a second provider: its own counter, its own closure, and a 404 here falls through to the next leg instead
    # of failing the office. Named separately because a ceiling is a fact about a model.
    "gemini-lite": {"base": lambda: config.GEMINI_BASE_URL, "key": lambda: config.GEMINI_API_KEY,
                    "model": lambda: config.GEMINI_LITE_MODEL, "daily": lambda: config.DAILY_GEMINI_LITE},
    "huggingface": {"base": lambda: config.HF_BASE_URL, "key": lambda: config.HF_TOKEN,
                    "model": lambda: config.HF_MODEL, "daily": lambda: config.DAILY_HF},
    "together": {"base": lambda: config.TOGETHER_BASE_URL, "key": lambda: config.TOGETHER_API_KEY,
                 "model": lambda: config.TOGETHER_MODEL, "daily": lambda: config.DAILY_TOGETHER},
    "mistral": {"base": lambda: config.MISTRAL_BASE_URL, "key": lambda: config.MISTRAL_API_KEY,
                "model": lambda: config.MISTRAL_MODEL, "daily": lambda: config.DAILY_MISTRAL},
    # github is defined but deliberately NOT in the automatic chain. Its endpoint answers 200 with the body "OK"
    # to a bogus token exactly as it does to a real one, so it can never answer a chat request and its health can
    # never fail for the right reason. A provider whose check cannot fail looks like capacity and is worse than an
    # absent one. The key stays in the vault; naming github in LLM_CHAIN is an explicit opt-in for the day a
    # working endpoint is verified. Proof of a working call is a body that parses as a chat completion with
    # choices in it - never a 200.
    "github": {"base": lambda: config.GITHUB_MODELS_BASE_URL, "key": lambda: config.GITHUB_MODELS_TOKEN,
               "model": lambda: config.GITHUB_MODELS_MODEL, "daily": lambda: config.DAILY_GITHUB_MODELS},
    "ollama": {"base": lambda: config.OLLAMA_BASE_URL, "key": lambda: "", "model": lambda: config.OLLAMA_MODEL,
               "daily": lambda: 0},
}

_SPENT = {}                      # (provider, utc day) -> calls spent: the real count, never a sentinel
# (provider, utc day) -> {"reason", "at", "detail"}. One number set to 10**9 used to mean both "the provider
# refused" and "we decided it was done", and by the time anyone looked the difference was gone. The count stays a
# count; being closed is a separate fact with a reason and a time.
_EXHAUSTED = {}
RATE_WAIT = 20                    # seconds to wait when a provider rate-limits us, before asking once more
PROVIDER_ERRORS = []            # every provider's own refusal, even when the next provider then answered
LAST_ERRORS = []                 # the last few "every provider failed" reasons, newest last, for the operator
LAST_ERRORS_LOCK = threading.Lock()
_SPENT_LOCK = threading.Lock()


def _day():
    return int(time.time() // 86400)


def spent(provider):
    _load_spend()
    with _SPENT_LOCK:
        return _SPENT.get((provider, _day()), 0)


def charge(provider, n=1):
    with _SPENT_LOCK:
        key = (provider, _day())
        _SPENT[key] = _SPENT.get(key, 0) + n
    _persist_spend()


def exhaust(provider, reason="provider", detail="", model=""):
    """Stop asking this provider today, and record who decided that and when.

    The model travels with the record: "no credit" is a statement about a model, not about every model a provider
    serves. On 19 Dec a 402 earned by a paid model kept every :free model on the same provider unreachable until
    midnight, which is the difference between a free route that works and one that looks broken.
    """
    with _SPENT_LOCK:
        _EXHAUSTED[(provider, _day())] = {"reason": reason, "at": int(time.time()), "detail": str(detail)[:200],
                                          "model": str(model or "")}
    _persist_refusal(provider, reason, detail)
    _persist_spend()


def exhausted(provider, model=None):
    """{"reason", "at", "detail"} when this provider is closed for today, else None.

    A closure recorded against one model does not close the provider for a different one: the question "can this
    model answer" is not answered by a refusal that named another."""
    _load_spend()
    with _SPENT_LOCK:
        rec = _EXHAUSTED.get((provider, _day()))
    if not rec: return None
    was = str(rec.get("model") or "")
    if model and was and was != str(model): return None
    # A closure recorded before the model was part of the record says only "no credit". Credit cannot be the reason
    # a model that costs nothing is unreachable, so a free model is still asked. Without this a paid-model 402 from
    # earlier in the day kept every :free model closed until midnight - a free route that looks broken.
    if not was and model and config.is_free_model(str(model)) and "402" in str(rec.get("reason") or ""):
        return None
    # A closure recorded by the old rule - any 429 carrying Google's "exceeded your current quota" wording counted as a
    # day - is not evidence of a day: the detail it kept names no day window, so the leg is asked again. A real daily
    # refusal keeps its "tokens per day" or "per day" in the detail and stays closed.
    if "daily limit" in str(rec.get("reason") or "") and not day_window(rec.get("detail")):
        return None
    return rec


# The counter used to live only in this module's memory. A deploy restarted the process and the office believed it
# had spent nothing, while the provider's daily allowance was still gone: the next hour was spent learning that the
# expensive way, a refusal at a time. The counts live in the install's own database now, keyed by provider and day,
# and the day in the key is what makes them expire by themselves.
_SPEND_LOADED = False


def _spend_key(k):
    provider, day = k.split("|", 1)
    try: day = int(day)                 # the in-memory key is (provider, int day): a string here would never match
    except ValueError: pass
    return provider, day


def _load_spend():
    """Read what today already spent, once per process."""
    global _SPEND_LOADED
    if _SPEND_LOADED: return
    _SPEND_LOADED = True
    try:
        from . import db, tenancy
        with tenancy.scoped(None, None):            # the install's own database, not a company's
            raw = db.q1("SELECT v FROM meta WHERE k='llm_spend'")
            got = json.loads((raw or {}).get("v") or "{}")
            ex = db.q1("SELECT v FROM meta WHERE k='llm_exhausted'")
            gone = json.loads((ex or {}).get("v") or "{}")
        with _SPENT_LOCK:
            for k, v in got.items():
                try: _SPENT[_spend_key(k)] = int(v)
                except (ValueError, TypeError): pass
            for k, v in gone.items():
                try: _EXHAUSTED[_spend_key(k)] = v
                except (ValueError, TypeError): pass
    except Exception:
        pass                                        # a database that cannot be read must not stop a call


def _persist_spend():
    """Write today's counts where a restart can find them. Best effort: a call is worth more than its bookkeeping."""
    try:
        from . import db, tenancy
        with _SPENT_LOCK:
            spend = {f"{p}|{d}": n for (p, d), n in _SPENT.items()}
            gone = {f"{p}|{d}": v for (p, d), v in _EXHAUSTED.items()}
        with tenancy.scoped(None, None):
            db.meta_put("llm_spend", json.dumps(spend))
            db.meta_put("llm_exhausted", json.dumps(gone))
    except Exception:
        pass


def _persist_refusal(provider, reason, detail=""):
    """Write the refusal where a restart cannot lose it, next to the provider's own words.

    Two places: the last one, for the operator reading why the office is quiet right now, and an append-only log, so
    the day's row can say which provider refused and how often after the process has been restarted (which, on a
    product that ships most days, is most days)."""
    try:
        from . import db as _db            # imported here: llm is imported by modules that db depends on
        _db.meta_put("last_refusal", json.dumps({"provider": provider, "reason": reason, "at": int(time.time()),
                                                 "detail": str(detail)[:400]}, ensure_ascii=False))
        _db.log_refusal(provider, reason, detail)
    except Exception:
        pass


_PHASE = threading.local()
_PHASE_CALLS = {}
_PHASE_LOCK = threading.Lock()


def set_phase(name):
    """Say what the next model call is for: plan, classify, review, or task.

    "13.9 calls per completed task" says the office spends a lot and nothing about where. Every reduction attempt
    needs the split: a plan read from the store and a review that costs a call are different problems with different
    fixes, and without this number the only way to know was to guess and re-measure."""
    _PHASE.name = str(name or "other")


def _note_phase_call():
    name = getattr(_PHASE, "name", "other")
    with _PHASE_LOCK:
        _PHASE_CALLS[name] = _PHASE_CALLS.get(name, 0) + 1


def phase_calls():
    with _PHASE_LOCK:
        return dict(_PHASE_CALLS)


def open_legs(tools=True):
    """The providers that could answer a request right now, by the same rules complete() uses.

    The caller needs this before it accepts work: a chain whose every leg is closed by its own day cannot serve the
    goal, and telling the person at submit time is honest, while planning the work and parking it until midnight
    looks like the product and is not."""
    out = []
    for label, _p in _chain():
        if tools and PROVIDERS.get(label, {}).get("tools", True) is False: continue
        cap = PROVIDERS.get(label, {}).get("daily", lambda: 0)()
        if exhausted(label) or (cap and spent(label) >= cap): continue
        out.append(label)
    return out


def provider_report():
    """What the router knows right now: who is in the chain, what each has spent today, and what it can give."""
    out = []
    for label, p in _chain():
        d = PROVIDERS.get(label, {}).get("daily", lambda: 0)()
        closed = exhausted(label)
        out.append({"provider": label, "spent_today": spent(label), "daily": d,
                    # The model string, because a ceiling is a fact about a model: 20 a day is 3.8-flash and 500 is
                    # flash-lite on the same key, and without this line the operator cannot see which one is refused.
                    "model": getattr(p, "model", None),
                    "exhausted_reason": (closed or {}).get("reason"), "exhausted_at": (closed or {}).get("at")})
    return out


def _make(label):
    spec = PROVIDERS[label]
    base = spec["base"]()
    key = spec["key"]()
    if not base: return None
    if not key and "127.0.0.1" not in base and "localhost" not in base: return None
    return OpenAICompatLLM(base, key, spec["model"](), label)


def _chain():
    """The providers to try, in order. LLM_CHAIN names them ("groq,openrouter"); with no chain set, every provider
    that has a key is in it, so adding a key is all it takes to add capacity."""
    names = [n.strip().lower() for n in (config.LLM_CHAIN or "").split(",") if n.strip()]
    if not names:
        # A provider is in the chain only if it has a key. A local model has to be asked for by name: a chain that
        # quietly starts with a localhost address spends every first call waiting for a connection that is not there.
        names = [n for n in ("openrouter", "groq", "cerebras", "gemini", "gemini-lite", "huggingface", "together", "mistral")
                 if PROVIDERS[n]["key"]()]
    out = []
    for name in names:
        if name not in PROVIDERS: continue
        llm = _make(name)
        if llm is not None: out.append((name, llm))
    # A provider that has a key but is not named in LLM_CHAIN is still capacity, and adding a key should be all it
    # takes to add it. It goes after the named ones, so the chain's own order is never overridden; the office just
    # stops running out of providers because nobody remembered to edit a comma-separated list.
    for name in ("openrouter", "groq", "cerebras", "gemini", "gemini-lite", "huggingface", "together", "mistral"):
        if name in names: continue
        llm = _make(name)
        if llm is not None: out.append((name, llm))
    return out


def get_llm():
    if config.LLM_PROVIDER == "mock": return MockLLM()
    chain = _chain()
    if len(chain) > 1: return RouterLLM(chain)
    if chain: return chain[0][1]
    return OpenAICompatLLM() if config.is_compat() else AnthropicLLM()






