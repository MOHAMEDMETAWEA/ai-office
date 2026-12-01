#!/usr/bin/env python3
"""Structural readiness check for a skill folder or pack before you publish it. Read-only, standard library only, no network access.
Usage:  python3 skill_lint.py PATH_TO_FOLDER_OR_UNPACKED_ZIP
Checks every SKILL.md (frontmatter, description quality, structure, referenced files) and the package (file types, sizes, counts, scripts).
It checks STRUCTURE only. It does not replace reading your own skill, testing it in a real agent, or the marketplace's own security review.
"""
import ast, os, re, sys

BANNED_EXT = {".exe", ".dll", ".so", ".dylib", ".bin", ".app", ".dmg", ".msi", ".deb", ".rpm", ".wasm", ".class", ".jar", ".war"}
BANNED_DIRS = {"node_modules", "site-packages", ".venv", "venv", "env"}
FIELDS_USED_BY_FORM = ["summary", "version", "tags", "keywords", "use_cases"]
KEBAB = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SEMVER = re.compile(r"^\d+(?:\.\d+){0,2}$")
SECTIONS = [("when to use", r"when to use|use when|use this|trigger"), ("procedure", r"procedure|steps|workflow|process|method"),
            ("output format", r"output|format|report|deliverable|template"), ("limits / edge cases", r"anti-?pattern|pitfall|edge case|limit|mistake|do not|never")]


def frontmatter(text):
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text, re.S)
    if not m: return None, text
    meta, key = {}, None
    for line in m.group(1).splitlines():
        if re.match(r"^\s+-\s+", line) and key:
            meta[key] = (meta[key] if isinstance(meta[key], list) else []) + [line.split("-", 1)[1].strip()]
        elif ":" in line and not line.startswith(" "):
            key, val = line.split(":", 1); key = key.strip(); val = val.strip()
            meta[key] = [x.strip() for x in val[1:-1].split(",") if x.strip()] if val.startswith("[") and val.endswith("]") else val
    return meta, m.group(2)


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0
    root = argv[0]
    if not os.path.isdir(root):
        sys.exit(f"Not a folder: {root}")
    issues = []                                   # (severity, where, message)
    def add(sev, where, msg): issues.append((sev, where, msg))
    skill_files, all_files = [], []
    for d, dirs, files in os.walk(root):
        for bad in [x for x in dirs if x in BANNED_DIRS]:
            add("ERROR", os.path.relpath(os.path.join(d, bad), root), "bundled dependency/environment folder is not allowed")
        dirs[:] = [x for x in dirs if not x.startswith(".") and x != "__MACOSX" and x not in BANNED_DIRS]
        for f in files:
            if f.startswith("._") or f == ".DS_Store": continue
            p = os.path.join(d, f); all_files.append(p)
            if f == "SKILL.md": skill_files.append(p)
    if not skill_files:
        add("ERROR", ".", "no SKILL.md found")
    if len(all_files) > 200: add("WARN", ".", f"{len(all_files)} files; a buyer's agent may receive only the first 200 text files")
    names = {}
    for p in all_files:
        rel = os.path.relpath(p, root); ext = os.path.splitext(p)[1].lower(); size = os.path.getsize(p)
        if ext in BANNED_EXT: add("ERROR", rel, f"executable/binary file type {ext} will be rejected")
        if size > 1_000_000: add("WARN", rel, f"large file ({size / 1e6:.1f} MB)")
        if ext in (".png", ".jpg", ".jpeg", ".gif", ".pdf", ".webp"): add("INFO", rel, "agents cannot read images/PDFs from a marketplace listing: put anything the agent needs in text")
        if ext == ".py":
            try:
                with open(p, encoding="utf-8") as fh: src = fh.read()
                if size > 20_000: add("WARN", rel, f"script is {size / 1000:.0f} KB; keep logic under about 20 KB or split it")
                tree = ast.parse(src)
                std = getattr(sys, "stdlib_module_names", set())
                mods = {n.name.split(".")[0] for x in ast.walk(tree) if isinstance(x, ast.Import) for n in x.names} | {x.module.split(".")[0] for x in ast.walk(tree) if isinstance(x, ast.ImportFrom) and x.module and x.level == 0}
                extra = sorted(m for m in mods if std and m not in std)
                if extra: add("WARN", rel, f"imports non-standard-library modules {extra}: the buyer may not have them installed")
                if any(isinstance(n, ast.Name) and n.id == "__file__" for n in ast.walk(tree)): add("WARN", rel, "uses __file__: scripts may run from a temporary file and cannot rely on sibling files; embed the data inside the script")
                if not ast.get_docstring(tree): add("INFO", rel, "no module docstring: explain usage and inputs at the top")
            except SyntaxError as e:
                add("ERROR", rel, f"Python syntax error: {e.msg} (line {e.lineno})")
            except UnicodeDecodeError:
                add("ERROR", rel, "script is not valid UTF-8 text")
    for p in skill_files:
        rel = os.path.relpath(p, root); base = os.path.dirname(p)
        text = read(p)
        meta, body = frontmatter(text)
        if meta is None:
            add("ERROR", rel, "missing frontmatter (--- block with name and description at the top)"); meta = {}
        name, desc = meta.get("name"), meta.get("description")
        if not name: add("ERROR", rel, "frontmatter has no 'name'")
        elif not KEBAB.match(str(name)): add("INFO", rel, f"name '{name}' is not lowercase-kebab-case (listings convert it to words; kebab-case converts cleanly)")
        if name: names.setdefault(name, []).append(rel)
        if not desc: add("ERROR", rel, "frontmatter has no 'description' (the agent picks skills by it)")
        else:
            d = str(desc)
            if len(d) < 50: add("WARN", rel, f"description is short ({len(d)} chars): say what it does AND when to use it")
            if len(d) > 300: add("WARN", rel, f"description is long ({len(d)} chars): keep it to 1-2 sentences")
            if not re.match(r"(?i)^(use |when |for )|^[A-Za-z][A-Za-z-]*s ", d): add("INFO", rel, "description does not start with a clear action or trigger phrase")
        for k in FIELDS_USED_BY_FORM:
            if k not in meta: add("INFO", rel, f"no '{k}' in frontmatter (the listing form can read it)")
        if "version" in meta and not SEMVER.match(str(meta["version"])): add("WARN", rel, f"version '{meta['version']}' is not like 1 or 1.0.0")
        if len(body.strip()) < 500: add("WARN", rel, "body is very short: add procedure, output format and limits")
        if len(body) > 15000: add("WARN", rel, f"body is {len(body):,} characters: move detail into references/ files and link them")
        if not re.search(r"(?m)^# ", body): add("INFO", rel, "no top-level '# Title' heading")
        heads = " ".join(re.findall(r"(?mi)^#{1,4} (.*)$", body)) + " " + body[:600]
        for label, rx in SECTIONS:
            if not re.search(rx, heads, re.I): add("WARN", rel, f"no clear '{label}' section")
        for ref in set(re.findall(r"`((?:references|scripts|templates|shared)/[\w./-]+)`", body)):
            if not os.path.exists(os.path.join(base, ref)) and not os.path.exists(os.path.join(root, ref)): add("ERROR", rel, f"refers to missing file {ref}")
        if re.search(r"(?i)\b(TODO|TBD|FIXME|lorem ipsum)\b", body): add("WARN", rel, "contains TODO/TBD/placeholder text")
    for n, where in names.items():
        if len(where) > 1 and len(skill_files) > 1: add("ERROR", ", ".join(where), f"duplicate skill name '{n}' inside one package")
    errors = sum(1 for s, _, _ in issues if s == "ERROR"); warns = sum(1 for s, _, _ in issues if s == "WARN")
    score = max(0, 100 - 20 * errors - 4 * warns)
    print(f"# Skill readiness: {root}\n")
    print(f"- SKILL.md files: {len(skill_files)} | files: {len(all_files)} | errors: {errors} | warnings: {warns} | score: {score}/100")
    print("- Verdict: " + ("NOT READY: fix the errors first" if errors else "ALMOST READY: review the warnings" if warns else "READY (structure): now test it in a real agent"))
    for sev in ("ERROR", "WARN", "INFO"):
        items = [(w, m) for s, w, m in issues if s == sev]
        if items:
            print(f"\n## {sev} ({len(items)})")
            for w, m in sorted(items): print(f"- `{w}`: {m}")
    print("\n## Still on you\n- Run the skill in a real agent with 3 normal prompts, 2 vague prompts and 2 prompts it should NOT trigger on.\n- Read every file as a buyer would. Remove anything you would not want reviewed: secrets, personal data, internal names, client material.\n- Confirm you own everything you ship (code, text, data) and that your license/IP obligations allow selling it.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
