"""Artefacts: the proof a task is done, kept where the owner can open it.

A sentence in a report is a claim. A file that exists, with a name, a size and a route that serves it back to the
person who owns the workspace, is evidence. This module owns that one idea so the tool that writes it, the gate
that refuses an unproven task and the route that serves it cannot disagree about what counts.

Only files for now. A URL counts when the office actually fetched it and a screenshot counts when a browser ran,
and neither of those paths exists yet: adding them to this module without the thing that produces them would be
the decoration this whole feature exists to prevent.

Where the bytes live: in the database, next to the row that names the file. They used to live only on the
container's disk, which a deploy wipes, so the task row survived and the file did not - the board showed a proof
chip and the link returned "that file is not there". The disk is now a cache in front of the store, and the
store is what `exists` answers from.
"""
import json, os, re

from . import config, db

MAX_BYTES = 400_000                     # one deliverable, not a dataset; the office writes documents
SAFE = re.compile(r"[^A-Za-z0-9._\u0600-\u06FF -]+")
KINDS = ("file",)


def safe_name(name):
    """A file name that cannot climb out of its task folder, in Arabic or Latin."""
    base = os.path.basename(str(name or "").replace("\\", "/")).strip().strip(".")
    base = SAFE.sub("-", base)[:120].strip("-")
    return base or "deliverable.md"


def _ctype(name):
    """The content type for the route, from the file's own extension."""
    n = (name or "").lower()
    if n.endswith((".md", ".markdown")): return "text/markdown; charset=utf-8"
    if n.endswith((".html", ".htm")): return "text/html; charset=utf-8"
    if n.endswith(".csv"): return "text/csv; charset=utf-8"
    if n.endswith(".json"): return "application/json; charset=utf-8"
    if n.endswith(".rtf"): return "application/rtf"
    return "text/plain; charset=utf-8"


# What a text deliverable can actually be, checked against the bytes instead of trusted from the writer's name.
# A teammate that was asked for Word wrote an RTF document and called it .docx; the customer opened it and their
# machine said the file was broken. The extension is now a fact about the content, not a label someone chose.
_SNIFF = (
    ("{\\rtf", ".rtf", "application/rtf"),
    ("<!doctype html", ".html", "text/html; charset=utf-8"),
    ("<html", ".html", "text/html; charset=utf-8"),
)
BINARY_EXT = (".docx", ".xlsx", ".pptx", ".pdf", ".zip", ".png", ".jpg", ".jpeg", ".gif", ".mp4", ".mp3", ".webp")
TEXT_EXT = (".md", ".markdown", ".txt", ".csv", ".json", ".html", ".htm", ".rtf")


def sniff(content):
    """(extension, content type) read from the content itself. Only for text the office writes; a real binary
    never reaches here, because write() only ever receives text."""
    s = (content or "").lstrip()
    for prefix, ext, ctype in _SNIFF:
        if s.lower().startswith(prefix): return ext, ctype
    if s[:1] in ("{", "["):
        try:
            json.loads(s); return ".json", "application/json; charset=utf-8"
        except ValueError:
            pass
    if s.startswith("#") or "\n## " in s or "\n- " in s or "\n|" in s:
        return ".md", "text/markdown; charset=utf-8"
    return ".txt", "text/plain; charset=utf-8"


def honest_name(name, content):
    """The writer's name, with an extension that matches the content. Returns (name, note).

    The stem is the writer's: it is what the person asked for and what the task is about. Only the extension is
    corrected, and only when the content says it is something else - so a Markdown report saved as .docx becomes
    .md, and an RTF document saved as .docx becomes .rtf, which is the file the customer can actually open."""
    base = safe_name(name)
    ext, _ctype_now = sniff(content)
    stem, dot, given = base.rpartition(".")
    given = (dot + given.lower()) if dot else ""
    if given in TEXT_EXT or given in BINARY_EXT:
        if given in BINARY_EXT and ext in (".md", ".txt", ".rtf", ".json", ".html"):
            fixed = (stem or base) + ext
            label = {".md": "Markdown", ".txt": "plain text", ".rtf": "RTF", ".json": "JSON", ".html": "HTML"}[ext]
            return fixed, (f" The name said {given}, but the content is {label}, so it is saved as {fixed} - "
                           f"the extension now says what the file really is.")
        if given == ".markdown" and ext == ".md":
            return (stem or base) + ".md", ""
        return base, ""
    return (base or "deliverable") + ext, ""


def folder(task_id):
    return os.path.join(config.DATA_DIR, "artefacts", str(task_id))


def path_for(task_id, name):
    """The one place a path is built, so a request can never name a file outside its own task folder."""
    d, n = folder(task_id), safe_name(name)
    p = os.path.join(d, n)
    return p if os.path.dirname(os.path.abspath(p)) == os.path.abspath(d) else None


def unique_in_goal(task_id, name):
    """The same file name twice in one goal is not evidence the owner can tell apart.

    The bytes are already kept per task, so nothing is overwritten - but a report that names
    "morning-brief.md" twice leaves the owner, and the General Manager approving it, unable to say which
    version is which. On a collision the name gets a short, stable suffix from the task id, so the two are
    distinguishable everywhere the name is shown."""
    t = db.get_task(task_id) or {}
    gid = t.get("goal_id")
    if not gid: return name
    for other in db.list_tasks(gid):
        if other["id"] != task_id and other.get("artefact") == name:
            stem, dot, ext = name.rpartition(".")
            suffix = str(task_id).split("_")[-1][:6]
            return f"{stem or name}-{suffix}{dot + ext if dot else ''}"
    return name


def write(task_id, name, content):
    """Keep the deliverable and record it on the task. Returns the sentence the employee reads back."""
    data = (content or "").encode("utf-8")
    if not data.strip():
        return "Error: the file is empty, so it proves nothing. Write the deliverable first, then save it."
    if len(data) > MAX_BYTES:
        return f"Error: {len(data)} bytes is larger than one artefact may be ({MAX_BYTES}). Split it or trim it."
    n, note = honest_name(name, content)
    n = unique_in_goal(task_id, n)
    ctype = _ctype(n)
    try:
        db.save_artefact_bytes(task_id, n, data, ctype)     # the copy a deploy cannot take away
    except Exception as e:
        return (f"Error: the file could not be kept where the owner can still open it after the next deploy "
                f"({type(e).__name__}: {e}). Nothing was recorded, so this task stays unproven until it is.")
    p = path_for(task_id, n)
    try:
        os.makedirs(folder(task_id), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    except OSError:
        pass                                                # the disk is a cache; the store is the copy that counts
    db.set_artefact(task_id, "file", n, n)
    return (f"Wrote {n} ({len(data)} bytes). The owner can open it from this task's card, and this file is what "
            f"makes the task provable." + note)


def read(task_id, name):
    """(bytes, content type) for the route, or (None, None) when there is nothing there.

    The disk first because it is local and free, the store second because a deploy empties the disk. A file
    recovered from the store is written back to disk, so only the first read after a deploy crosses the network."""
    p = path_for(task_id, name)
    if p and os.path.isfile(p):
        with open(p, "rb") as f:
            return f.read(), _ctype(p)
    body, ctype = db.load_artefact_bytes(task_id, safe_name(name))
    if body is None:
        return None, None
    if p:
        try:
            os.makedirs(folder(task_id), exist_ok=True)
            with open(p, "wb") as f:
                f.write(body)
        except OSError:
            pass
    return body, ctype or _ctype(name)


def exists(task_id, name, stored=None):
    """Whether the owner can open this file right now - the question the board is supposed to be answering.

    `stored` is the set from db.stored_artefact_names(); a caller rendering many cards passes it once so the
    page costs one query instead of one per card."""
    p = path_for(task_id, name)
    if p and os.path.isfile(p):
        return True
    n = safe_name(name)
    if stored is not None:
        return (task_id, n) in stored
    return db.has_artefact_bytes(task_id, n)


def proven(task_id):
    """A task is proven when it names a file, that file can be fetched, and there is something in it.

    One rule, asked by the gate that closes a task and by the board that shows it, so "done" cannot mean one thing
    to the run and another to the person reading the card. Existence alone was not enough: a zero-byte file passed
    this check, the card said done, and the link opened an empty page while the office believed it had delivered."""
    t = db.get_task(task_id) or {}
    name = t.get("artefact")
    if not (name and exists(task_id, name)): return False
    body, _ = read(task_id, name)
    if not body: return False
    text = body.decode("utf8", "replace") if isinstance(body, bytes) else str(body)
    return len("".join(text.split())) >= 40


def missing_in(tasks, stored=None):
    """Ids of tasks marked done whose file cannot be fetched: the board's one source for "file missing"."""
    stored = db.stored_artefact_names() if stored is None else stored
    return {t["id"] for t in tasks
            if t.get("status") == "done" and t.get("artefact") and not exists(t["id"], t["artefact"], stored)}


