"""Artefacts: the proof a task is done, kept where the owner can open it.

A sentence in a report is a claim. A file that exists, with a name, a size and a route that serves it back to the
person who owns the workspace, is evidence. This module owns that one idea so the tool that writes it, the gate
that refuses an unproven task and the route that serves it cannot disagree about what counts.

Only files for now. A URL counts when the office actually fetched it and a screenshot counts when a browser ran,
and neither of those paths exists yet: adding them to this module without the thing that produces them would be
the decoration this whole feature exists to prevent.
"""
import os, re

from . import config, db

MAX_BYTES = 400_000                     # one deliverable, not a dataset; the office writes documents
SAFE = re.compile(r"[^A-Za-z0-9._\u0600-\u06FF -]+")
KINDS = ("file",)


def safe_name(name):
    """A file name that cannot climb out of its task folder, in Arabic or Latin."""
    base = os.path.basename(str(name or "").replace("\\", "/")).strip().strip(".")
    base = SAFE.sub("-", base)[:120].strip("-")
    return base or "deliverable.md"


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
    n = unique_in_goal(task_id, safe_name(name))
    p = path_for(task_id, n)
    os.makedirs(folder(task_id), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    db.set_artefact(task_id, "file", n, n)
    return (f"Wrote {n} ({len(data)} bytes). The owner can open it from this task's card, and this file is what "
            f"makes the task provable.")


def read(task_id, name):
    """(bytes, content type) for the route, or (None, None) when there is nothing there."""
    p = path_for(task_id, name)
    if not p or not os.path.isfile(p):
        return None, None
    with open(p, "rb") as f:
        body = f.read()
    ctype = "text/markdown; charset=utf-8" if p.endswith((".md", ".markdown")) else "text/plain; charset=utf-8"
    return body, ctype


def exists(task_id, name):
    p = path_for(task_id, name)
    return bool(p and os.path.isfile(p))
