"""Runs the analysis scripts that ship with the bundled skills (AI Engineer Toolkit).

Why this module exists: six bundled skills come with small Python scripts that do exact arithmetic
(retrieval metrics, paired statistics, cost models, CSV profiling, log summarising, skill linting).
A language model approximates arithmetic; these scripts do not. The scripts are part of the app, not
user content:

- They are read from `skills/<skill>/scripts/` in the repository (``skills.BUNDLED``), never from the
  office's skills folder, so a skill written by an agent or the CEO can never become executable code.
- Only the scripts listed in ``SCRIPTS`` can run, each with its own allow-list of command-line flags.
- No shell: the command is an argument list, the input is a temporary file, and the child gets a
  minimal environment (no API keys, no office settings) with a timeout.
- Read-only, standard library only, no network (verified in tests).
"""
import os, re, subprocess, sys, tempfile
from dataclasses import dataclass, field
from pathlib import Path
from . import skills

TIMEOUT_S = 20
MAX_OUTPUT = 8000
MAX_INPUT = 2_000_000          # characters of input text handed to a script
MAX_ARGS = 12

LEVELS = ("TRACE", "DEBUG", "INFO", "WARN", "ERROR", "CRITICAL")

def _int(v):
    if not re.fullmatch(r"\d{1,7}", v): raise ValueError(f"'{v}' is not a whole number")
    return v

def _small_int(v):
    if not re.fullmatch(r"[0-9]{1,3}", v): raise ValueError(f"'{v}' is not a whole number 0-999")
    return v

def _num_list(v):
    if not re.fullmatch(r"\d{1,4}(,\d{1,4}){0,19}", v): raise ValueError(f"'{v}' is not a comma-separated list of numbers, e.g. 1,3,5,10")
    return v

def _scores(v):
    if not re.fullmatch(r"-?\d{1,9}(\.\d{1,9})?(,-?\d{1,9}(\.\d{1,9})?){0,499}", v):
        raise ValueError(f"'{v[:40]}' is not a comma-separated list of numbers")
    return v

def _column(v):
    if not re.fullmatch(r"[A-Za-z0-9 _.\-]{1,60}", v): raise ValueError(f"'{v}' is not a column name")
    return v

def _level(v):
    if v.upper() not in LEVELS: raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    return v.upper()

def _delimiter(v):
    if v not in (",", ";", "\t", "|"): raise ValueError("delimiter must be one of , ; \\t |")
    return v

def _fraction(v):
    try: f = float(v)
    except ValueError: raise ValueError(f"'{v}' is not a number between 0 and 1")
    if not 0 <= f <= 1: raise ValueError(f"'{v}' is not a number between 0 and 1")
    return v

def _year(v):
    if not re.fullmatch(r"(19|20|21)\d\d", v): raise ValueError(f"'{v}' is not a year")
    return v

@dataclass
class Script:
    skill: str                                   # skill folder that owns the script
    file: str                                    # script file name inside <skill>/scripts/
    needs_input: bool = True                     # input text is written to a temp file and passed as the first argument
    values: dict = field(default_factory=dict)   # flag -> validator
    bare: tuple = ()                             # flags that take no value
    alternatives: tuple = ()                     # flags that can stand in for the input text
    input_name: str = "input.txt"                # friendly file name used in the script's report

SCRIPTS = {
    "rag_metrics": Script("rag-eval-designer", "rag_metrics.py", input_name="results.jsonl",
                          values={"--k": _num_list, "--bootstrap": _int, "--worst": _small_int}, bare=("--lenient",)),
    "paired_compare": Script("eval-driven-prompt-iteration", "paired_compare.py", needs_input=False, input_name="scores.jsonl",
                             values={"--a": _scores, "--b": _scores, "--seed": _int, "--boot": _int, "--perm": _int},
                             bare=("--lower-is-better",), alternatives=("--a", "--b")),
    "cost_model": Script("llm-cost-optimizer", "cost_model.py", needs_input=False, bare=("--sample",), input_name="config.json"),
    "profile_csv": Script("dataset-quality-audit", "profile_csv.py", input_name="data.csv",
                          values={"--target": _column, "--delimiter": _delimiter, "--max-rows": _int, "--top": _small_int}),
    "log_summarizer": Script("log-triage-debugging", "log_summarizer.py", input_name="app.log",
                             values={"--min-level": _level, "--top": _small_int, "--bucket": _int,
                                     "--new-fraction": _fraction, "--year": _year}),
}
LINT = "skill-publish-readiness"

def _path(spec) -> Path:
    return skills.BUNDLED / spec.skill / "scripts" / spec.file

def _env(tmp: str) -> dict:
    """Minimal environment: no API keys, no office settings, no user profile."""
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": tmp,
            "LC_ALL": "C.UTF-8", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}

def _exec(script: Path, argv: list, tmp: str, stdin_text: str = ""):
    if not script.exists(): raise ValueError(f"script missing from the repository: {script.name}")
    try:
        r = subprocess.run([sys.executable, str(script)] + argv, cwd=tmp, env=_env(tmp), timeout=TIMEOUT_S,
                           capture_output=True, text=True, input=stdin_text)
    except subprocess.TimeoutExpired:
        return f"Script stopped after {TIMEOUT_S}s (timeout). Give it less input or a smaller --max-rows.", 124
    out = r.stdout or ""
    if r.stderr.strip(): out += ("\n" if out else "") + "[stderr]\n" + r.stderr.strip()
    return out, r.returncode

def _cap(text: str) -> str:
    text = (text or "").strip()
    if len(text) > MAX_OUTPUT: text = text[:MAX_OUTPUT] + f"\n[output truncated at {MAX_OUTPUT} characters]"
    return text

def _flags(name: str, spec: Script, args) -> list:
    if args is None: args = []
    if not isinstance(args, list) or len(args) > MAX_ARGS: raise ValueError(f"args must be a list of at most {MAX_ARGS} strings")
    out, i = [], 0
    while i < len(args):
        tok = args[i]
        if not isinstance(tok, str) or not tok.startswith("--") or len(tok) > 40:
            raise ValueError(f"args must contain flags such as '--k' and their values; got {str(tok)[:40]!r}")
        if tok in spec.bare:
            out.append(tok); i += 1; continue
        if tok not in spec.values:
            allowed = ", ".join(list(spec.values) + list(spec.bare)) or "none"
            raise ValueError(f"'{tok}' is not a flag of {name}; allowed: {allowed}")
        if i + 1 >= len(args): raise ValueError(f"'{tok}' needs a value")
        out += [tok, str(spec.values[tok](args[i + 1]))]
        i += 2
    return out

def describe() -> str:
    """One line per script, for tool descriptions and the UI."""
    return "; ".join(f"{n} ({s.skill})" for n, s in SCRIPTS.items())

def run(name: str, payload: str = "", args=None) -> str:
    """Run one allow-listed script and return its report as text. Raises ValueError on bad requests."""
    spec = SCRIPTS.get(name)
    if not spec: raise ValueError(f"unknown script '{name}'. Available: {', '.join(SCRIPTS)}")
    payload = payload or ""
    if not isinstance(payload, str): raise ValueError("input must be text")
    if len(payload) > MAX_INPUT: raise ValueError(f"input is too large ({len(payload):,} characters, limit {MAX_INPUT:,})")
    argv = _flags(name, spec, args)
    has_alt = bool(spec.alternatives) and any(f in argv for f in spec.alternatives)
    if payload.strip() and has_alt:
        raise ValueError(f"'{name}' takes either input text or {', '.join(spec.alternatives)}, not both")
    if not payload.strip() and not has_alt:
        if spec.needs_input: raise ValueError(f"'{name}' needs input text (the data to analyse)")
        if spec.alternatives: raise ValueError(f"'{name}' needs input text or {', '.join(spec.alternatives)}")
    if not payload.strip() and not argv: argv = ["--sample"]     # cost_model: show the example config
    with tempfile.TemporaryDirectory() as tmp:
        if payload.strip():
            data = Path(tmp) / spec.input_name
            data.write_text(payload, "utf8")
            argv = [str(data)] + argv
        out, rc = _exec(_path(spec), argv, tmp)
        out = _cap(out) or "(the script printed nothing)"
        return out if rc == 0 else f"The script exited with code {rc}.\n{out}"

def lint(target: str = "all") -> dict:
    """Structural readiness check of a bundled skill folder (or the whole library, summarised per skill)."""
    target = (target or "all").strip()
    if target in ("all", "*"):
        return _lint_all()
    if not skills.NAME_RE.match(target): raise ValueError("invalid skill name")
    root = skills.BUNDLED / target
    if not root.is_dir(): raise ValueError(f"unknown bundled skill '{target}'")
    out, rc = _lint_run(root)
    return {"target": target, "errors": _count(out, "errors"), "warnings": _count(out, "warnings"),
            "exit_code": rc, "text": _cap(out) or "(no output)"}

def _lint_run(root: Path):
    with tempfile.TemporaryDirectory() as tmp:
        return _exec(skills.BUNDLED / LINT / "scripts" / "skill_lint.py", [str(root)], tmp)

def _count(text: str, key: str) -> int:
    m = re.search(rf"{key}: (\d+)", text or "")
    return int(m.group(1)) if m else -1

def _lint_all() -> dict:
    """One linter run over the library, then a per-skill table instead of thousands of lines of detail."""
    root = skills.BUNDLED
    out, rc = _lint_run(root)
    issues = {}
    for where, msg in re.findall(r"^- `([^`]+)`: (.+)$", out, re.M):
        parts = where.split("/")
        skill = parts[-2] if len(parts) > 1 and parts[-1] == "SKILL.md" else where
        issues.setdefault(skill, []).append(msg)
    names = sorted(p.name for p in root.iterdir() if (p / "SKILL.md").exists())
    rows = [(n, issues.get(n, [])) for n in names]
    errors, warnings = _count(out, "errors"), _count(out, "warnings")
    lines = [f"# Skill readiness: whole library ({len(names)} skills)",
             f"- errors: {errors} | warnings: {warnings} (the linter subtracts points per warning; per-skill scores are in the detail)",
             "", "| skill | issues | first issue |", "|---|---|---|"]
    for n, msgs in sorted(rows, key=lambda r: (-len(r[1]), r[0])):
        lines.append(f"| {n} | {len(msgs)} | {(msgs[0][:90] if msgs else 'clean')} |")
    lines += ["", "Detail for one skill: call this tool again with its name."]
    return {"target": "all", "errors": errors, "warnings": warnings, "exit_code": rc,
            "text": _cap("\n".join(lines))}
