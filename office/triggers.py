"""Trigger check for skill descriptions: does a request reach the skill it should?

A skill only helps if the agent loads it, and the agent picks skills by the one-line description in its system
prompt. This module measures that, using the prompt set in `office/trigger_prompts.json` (10 prompts that should
load each skill, 10 that should not, 5 vague ones).

Two methods, and they answer different questions:

  lexical  A deterministic router over the real descriptions: IDF-weighted word overlap, no model, no cost.
           It measures whether a description uses the words a request would use. Reproducible, and blind to
           paraphrase, so a miss is a lead, not a verdict.

  model    One model call per skill. The model sees the same "name: description" catalog the system prompt
           shows and names the one skill (or none) for each prompt. Closer to what an agent does, costs one
           call per skill.

Run:  python -m office.triggers --method lexical
      python -m office.triggers --method model --out /tmp/trig.json
      python -m office.triggers --compare /tmp/before.json --out /tmp/after.json
"""
import json, math, re, sys
from collections import Counter
from pathlib import Path
from . import config, skills

PROMPTS = Path(__file__).with_name("trigger_prompts.json")
SETS = ("trigger", "avoid", "vague")
STOP = set("""a an the and or of to for in on at is are was were be been being do does did i we you he she it they
my our your this that these those with without from as by if then than so not no can could should would will just
about into over under again more most some any all what which who whom how why when where there here have has had""".split())

def load(path=None) -> dict:
    data = json.loads(Path(path or PROMPTS).read_text("utf8"))
    check(data)
    return data

def check(data: dict) -> None:
    """Every skill in the set must have 10 / 10 / 5 prompts, and no prompt may appear twice."""
    seen = {}
    for skill, sets in data["skills"].items():
        for kind in SETS:
            items = sets.get(kind) or []
            want = 5 if kind == "vague" else 10
            if len(items) != want: raise ValueError(f"{skill}.{kind}: {len(items)} prompts, expected {want}")
        for kind in ("trigger", "avoid"):
            for item in sets[kind]:
                if item["source"] not in ("listing", "written"): raise ValueError(f"{skill}: unknown source {item['source']!r}")
        for kind in SETS:
            for text in texts(sets, kind):
                key = text.strip().lower()
                if key in seen: raise ValueError(f"prompt used twice: {skill}.{kind} and {seen[key]}: {text[:60]}")
                seen[key] = f"{skill}.{kind}"

def texts(sets, kind):
    return [i["text"] if isinstance(i, dict) else i for i in sets[kind]]

def catalog() -> dict:
    return dict(skills.list_skills())

def _tokens(text: str) -> list:
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOP and len(w) > 2]

def _idf(cat: dict) -> dict:
    df = Counter()
    for desc in cat.values(): df.update(set(_tokens(desc)))
    n = len(cat)
    return {t: math.log((n + 1) / (c + 1)) + 1 for t, c in df.items()}

def lexical_pick(prompt: str, cat: dict, idf: dict, floor: float = 0.22):
    """Return (skill or None, score, top three). Score is the share of the prompt's weighted words the description uses."""
    words = set(_tokens(prompt))
    if not words: return None, 0.0, []
    total = sum(idf.get(w, 1.0) for w in words)
    scored = sorted(((sum(idf.get(w, 1.0) for w in words if w in set(_tokens(d))) / total, n) for n, d in cat.items()), reverse=True)
    return (scored[0][1] if scored[0][0] >= floor else None), round(scored[0][0], 3), scored[:3]

MODEL_SYSTEM = ("You decide whether one skill should be loaded for a request. Given a skill (its name and its description, "
                "the only text an agent sees when it chooses) and a numbered list of requests, answer with the numbers of the "
                "requests that should load this skill, comma-separated, or the word none. Do not explain.\n"
                "Example:\nSKILL\npdf-summary: Summarises a PDF into bullet points.\nREQUESTS\n1. Summarise this PDF\n"
                "2. Write a login page\nAnswer: 1")

def model_picks(llm, prompts: dict, only=None):
    """One call per skill: the model sees that skill's real description and its 25 prompts, and answers with the numbers
    of the requests that should load it. Small answers keep free models inside their token budget."""
    cat = catalog()
    picks, usage = {}, {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    for skill, sets in prompts["skills"].items():
        if only and skill != only: continue
        batch = [t for kind in SETS for t in texts(sets, kind)]
        ask = "\n".join(f"{i}. {t}" for i, t in enumerate(batch, 1))
        msg = (f"SKILL\n{skill}: {cat[skill]}\n\nREQUESTS\n{ask}\n\n"
               f"Answer:")
        got = None
        for attempt in range(2):
            r = llm.complete(MODEL_SYSTEM, [{"role": "user", "content": msg}], [], config.LLM_MODEL, max_tokens=3000)
            usage["calls"] += 1; usage["input_tokens"] += r.input_tokens; usage["output_tokens"] += r.output_tokens
            got = _numbers("\n".join(b.text for b in r.blocks if getattr(b, "type", "") == "text"), len(batch))
            if got is not None: break
        picks[skill] = [skill if (i + 1) in (got or set()) else None for i in range(len(batch))]
        if got is None: picks[skill] = ["unparsed"] * len(batch)
    return picks, usage

def _numbers(text: str, n: int):
    """Parse '1, 4, 7' or 'none'. Returns a set of indexes, or None when the answer cannot be read."""
    line = next((l.strip() for l in (text or "").splitlines() if l.strip()), "")
    if not line: return None
    if line.lower().strip(" .") == "none": return set()
    nums = {int(x) for x in re.findall(r"\d{1,3}", line)}
    if not nums or any(not 1 <= x <= n for x in nums): return None
    return nums

def _split(picks, sets):
    i, out = 0, {}
    for kind in SETS:
        n = len(sets[kind]); out[kind] = picks[i:i + n]; i += n
    return out

def evaluate(prompts: dict, picks_by_skill: dict) -> dict:
    rows = {}
    for skill, sets in prompts["skills"].items():
        if skill not in picks_by_skill: continue
        p = _split(picks_by_skill[skill], sets)
        trig = texts(sets, "trigger")
        misses = [(trig[i], p["trigger"][i]) for i in range(len(trig)) if p["trigger"][i] != skill]
        false = [texts(sets, "avoid")[i] for i in range(len(p["avoid"])) if p["avoid"][i] == skill]
        rows[skill] = {"trigger_hits": len(trig) - len(misses), "trigger_total": len(trig),
                       "false_hits": len(false), "avoid_total": len(p["avoid"]),
                       "vague_hits": sum(1 for x in p["vague"] if x == skill), "vague_total": len(p["vague"]),
                       "misses": misses, "false": false, "picks": p}
    return rows

def summary(rows: dict) -> str:
    lines = ["| skill | should trigger | wrongly triggered | vague picked |", "|---|---|---|---|"]
    for skill, r in rows.items():
        lines.append(f"| {skill} | {r['trigger_hits']}/{r['trigger_total']} | {r['false_hits']}/{r['avoid_total']} | {r['vague_hits']}/{r['vague_total']} |")
    t = sum(r["trigger_hits"] for r in rows.values()); tn = sum(r["trigger_total"] for r in rows.values())
    f = sum(r["false_hits"] for r in rows.values()); fn = sum(r["avoid_total"] for r in rows.values())
    v = sum(r["vague_hits"] for r in rows.values()); vn = sum(r["vague_total"] for r in rows.values())
    lines.append(f"| **total** | **{t}/{tn}** | **{f}/{fn}** | **{v}/{vn}** |")
    return "\n".join(lines)

def detail(rows: dict) -> str:
    out = []
    for skill, r in rows.items():
        if not r["misses"] and not r["false"]: continue
        out.append(f"\n### {skill}")
        for text, got in r["misses"]: out.append(f"- missed: {text[:90]} -> {got or 'none'}")
        for text in r["false"]: out.append(f"- wrongly took: {text[:90]}")
    return "\n".join(out)

def run(method="lexical", only=None, llm=None) -> dict:
    prompts = load()
    if method == "lexical":
        cat, idf = catalog(), _idf(catalog())
        picks, usage = {}, {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        for skill, sets in prompts["skills"].items():
            if only and skill != only: continue
            picks[skill] = [lexical_pick(t, cat, idf)[0] for kind in SETS for t in texts(sets, kind)]
    elif method == "model":
        from .llm import get_llm
        picks, usage = model_picks(llm or get_llm(), prompts, only)
    else:
        raise ValueError("method must be lexical or model")
    rows = evaluate(prompts, picks)
    return {"method": method, "rows": rows, "usage": usage, "summary": summary(rows), "detail": detail(rows)}

def compare(before: dict, after: dict) -> str:
    lines = ["| skill | should trigger | wrongly triggered | change |", "|---|---|---|---|"]
    for skill in after["rows"]:
        b, a = before["rows"].get(skill), after["rows"][skill]
        if not b: continue
        d = (a["trigger_hits"] - b["trigger_hits"], a["false_hits"] - b["false_hits"])
        lines.append(f"| {skill} | {b['trigger_hits']} -> {a['trigger_hits']} | {b['false_hits']} -> {a['false_hits']} | "
                     f"{d[0]:+d} triggers, {d[1]:+d} false |")
    return "\n".join(lines)

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    def opt(name, default=None):
        if name in argv:
            i = argv.index(name); v = argv[i + 1] if i + 1 < len(argv) else None
            del argv[i:i + 2]; return v
        return default
    method = opt("--method", "lexical"); only = opt("--skill"); out = opt("--out"); before = opt("--compare")
    res = run(method, only)
    print(f"# Trigger check ({method})\n")
    print(res["summary"])
    if res["detail"]: print(res["detail"])
    u = res["usage"]
    print(f"\nmodel calls: {u['calls']} | tokens in/out: {u['input_tokens']}/{u['output_tokens']}")
    if before:
        print("\n## Before -> after\n"); print(compare(json.loads(Path(before).read_text()), res))
    if out:
        Path(out).write_text(json.dumps({k: res[k] for k in ("method", "rows", "usage")}, indent=1))
        print(f"\nsaved: {out}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
