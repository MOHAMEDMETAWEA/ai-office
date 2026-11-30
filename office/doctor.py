"""Run BEFORE a demo:  python -m office.doctor
Verifies against the REAL Anthropic API: key, model name, plain reply, tool-use round trip, web search, and one full mini-goal."""
import sys
from . import config, db, orchestrator, seed, tools
from .llm import get_llm

def _text(r): return " ".join(b.text for b in r.blocks if b.type == "text")

def run_checks(llm, model):
    out = []
    def check(name, fn, critical=True):
        try: out.append((name, True, str(fn())[:120], critical))
        except Exception as e: out.append((name, False, f"{type(e).__name__}: {e}"[:300], critical))
    def basic():
        r = llm.complete("You are a connectivity test.", [{"role": "user", "content": "Reply with exactly the word: pong"}], [], model, 50)
        assert "pong" in _text(r).lower(), f"unexpected reply {_text(r)!r}"; return _text(r)
    def tool_use():
        t = tools.REGISTRY["remember"]; spec = [{"name": t.name, "description": t.description, "input_schema": t.schema}]
        msgs = [{"role": "user", "content": "Call the remember tool once with note 'doctor check', then say done."}]
        r = llm.complete("Follow the instruction exactly.", msgs, spec, model, 300)
        calls = [b for b in r.blocks if b.type == "tool_use"]; assert calls and calls[0].name == "remember", "model did not call the tool"
        msgs += [{"role": "assistant", "content": r.raw_content}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": calls[0].id, "content": "Saved."}]}]
        r2 = llm.complete("Follow the instruction exactly.", msgs, spec, model, 100); return "tool round-trip ok: " + _text(r2)
    def search():
        msgs = [{"role": "user", "content": "Use web search: what is the capital of France? Answer in one word."}]
        for _ in range(4):
            r = llm.complete("Answer briefly.", msgs, [tools.SERVER_TOOLS["web_search"]], model, 500)
            if r.stop_reason != "pause_turn": break
            msgs.append({"role": "assistant", "content": r.raw_content})
        assert _text(r).strip(), "empty answer"; return _text(r)
    def mini_goal():
        g = orchestrator.run_goal("Write one slogan for a coffee brand (doctor test)", llm)
        ts = db.list_tasks(g["id"]); assert ts, "GM created no tasks"
        assert g["status"] in ("done", "needs_attention"), g["status"]
        return f"goal {g['status']}: {len(ts)} tasks, statuses {[t['status'] for t in ts]}"
    check("plain reply (key + model name)", basic); check("tool-use round trip", tool_use)
    if config.web_available(): check("web search tool", search, critical=False)
    check("mini goal end-to-end (GM plans, team works, report)", mini_goal, critical=False)
    return out

def main():
    if not config.api_key(): sys.exit("API key is not set (ANTHROPIC_API_KEY, or OPENROUTER_API_KEY when LLM_PROVIDER=openrouter).")
    seed.seed(); print(f"provider={config.LLM_PROVIDER}  model={config.LLM_MODEL}  web_search={'on' if config.web_available() else 'off'}\n")
    res = run_checks(get_llm(), config.LLM_MODEL)
    for n, ok, d, crit in res: print(f"{'PASS' if ok else ('FAIL' if crit else 'WARN')}  {n}\n      {d}")
    if any(not ok and c for _, ok, _, c in res): sys.exit("\nCritical check failed. Fix the above before the demo.")
    if any(not ok for _, ok, _, c in res): print("\nNon-critical issue: if web search failed set WEB_SEARCH=0 (researcher will answer without live search).")
    else: print("\nAll checks passed.")

if __name__ == "__main__": main()
