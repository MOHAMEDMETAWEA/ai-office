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
import io, json, os, re, zipfile

from . import config, db

MAX_BYTES = 400_000                     # one deliverable, not a dataset; the office writes documents
SAFE = re.compile(r"[^A-Za-z0-9._\u0600-\u06FF -]+")
KINDS = ("file",)


def safe_name(name):
    """A file name that cannot climb out of its task folder, in Arabic or Latin."""
    base = os.path.basename(str(name or "").replace("\\", "/")).strip().strip(".")
    base = SAFE.sub("-", base)
    base = re.sub(r"\s+", "-", base).strip("-")      # a space in a name is a link that does not open
    base = base[:120].strip("-")
    return base or "deliverable.md"


def _ctype(name):
    """The content type for the route, from the file's own extension."""
    n = (name or "").lower()
    if n.endswith((".md", ".markdown")): return "text/markdown; charset=utf-8"
    if n.endswith((".html", ".htm")): return "text/html; charset=utf-8"
    if n.endswith(".csv"): return "text/csv; charset=utf-8"
    if n.endswith(".json"): return "application/json; charset=utf-8"
    if n.endswith(".rtf"): return "application/rtf"
    if n.endswith(".docx"): return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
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


# A real Word file, built here rather than promised. A teammate asked for .docx wrote plain text and called it
# .docx; Word then refused the file or showed a wall of symbols. These three parts are all a .docx is, and an
# Arabic paragraph carries RTL and bidi or Word draws the words in the wrong order - a file that looks like work
# while being unreadable. Checked by opening the output in LibreOffice and reading the text back out of its PDF.
DOCX_CT = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
           '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
           '<Default Extension="xml" ContentType="application/xml"/>'
           '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
           'wordprocessingml.document.main+xml"/></Types>')
DOCX_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
             'officeDocument" Target="word/document.xml"/></Relationships>')
ARABIC = re.compile(r"[\u0600-\u06FF]")


def _x(t):
    return (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


# Markdown is a format for a screen. A document that carries it is the office handing its customer its own
# plumbing: the first Word file this office delivered opened with "**التاريخ:** 2026-12-19". The marks are turned
# into what Word draws (a bold run, plain text, a link written out) at write time, so the file is the deliverable
# and not the source of one.
_MARKS = re.compile(r"\*\*(.+?)\*\*|__(.+?)__|`([^`]+)`|\[([^\]]+)\]\(([^)]+)\)")
_RULE = re.compile(r"^\s*([-*_])\1{2,}\s*$")


def _run(text, bold=False):
    rtl = bool(ARABIC.search(text))
    rpr = ("<w:rPr>" + ("<w:b/>" if bold else "") +
           ('<w:rtl/><w:lang w:bidi="ar-EG"/>' if rtl else "") + "</w:rPr>")
    return f'<w:r>{rpr}<w:t xml:space="preserve">{_x(text)}</w:t></w:r>'


def _runs(line, bold=False):
    """One line as Word runs: **bold** becomes bold, `code` becomes plain, [text](url) is written out."""
    out, pos = [], 0
    for m in _MARKS.finditer(line or ""):
        if m.start() > pos: out.append(_run(line[pos:m.start()], bold))
        strong, strong2, code, label, url = m.groups()
        if strong or strong2: out.append(_run(strong or strong2, True))
        elif code: out.append(_run(code, bold))
        else: out.append(_run(f"{label} ({url})", bold))
        pos = m.end()
    if pos < len(line or ""): out.append(_run(line[pos:], bold))
    return "".join(out) or _run("", bold)


def _docx_para(line, bold=False):
    rtl = bool(ARABIC.search(line))
    ppr = "<w:pPr><w:bidi/></w:pPr>" if rtl else ""
    return f'<w:p>{ppr}{_runs(line, bold)}</w:p>'


def text_of(name, body):
    """The text inside a produced file, for the teammate who has to read it.

    read_file used to hand a reviewer the raw bytes of a .docx decoded as utf-8, which is a zip: the reviewer got a
    page of symbols and honestly answered "I cannot read this", so every goal that produced a Word file and then
    reviewed it ended unproven. Paragraphs are returned in document order, which is the order a person reads them."""
    n = (name or "").lower()
    if n.endswith((".docx", ".pptx", ".xlsx")):
        import io, re, zipfile
        part = {"docx": "word/document.xml", "pptx": None, "xlsx": None}
        if not n.endswith(".docx"):
            return None, "this office can read .docx text; " + n.rsplit(".", 1)[-1] + " is a format it does not extract"
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                xml = z.read(part["docx"]).decode("utf-8", "replace")
        except Exception:
            return None, "the file is named .docx but it is not a readable Word document"
        # A paragraph is </w:p>; a line break inside one is <w:br/>. Turn both into newlines BEFORE dropping tags so
        # the text keeps the shape the author wrote, then drop the tags.
        xml = xml.replace("<w:br/>", "\n").replace("</w:p>", "\n")
        text = re.sub(r"<[^>]+>", "", xml)
        text = (text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                    .replace("&quot;", '"').replace("&apos;", "'"))
        return "\n".join(ln.strip() for ln in text.splitlines() if ln.strip()), None
    if n.endswith(BINARY_EXT):
        return None, "this office cannot read the text inside a " + n.rsplit(".", 1)[-1] + " file"
    return body.decode("utf-8", "replace"), None


def docx_bytes(text):
    """A real .docx from Markdown-ish plain text: the zip Word opens, with RTL where the line is Arabic."""
    body = []
    for ln in (text or "").replace("\r\n", "\n").split("\n"):
        s = ln.rstrip()
        if _RULE.match(s): continue                    # a horizontal rule is a screen decoration, not a line of text
        s = re.sub(r"^\s*>\s?", "", s)                 # a quote is still the words; the ">" is the markdown
        if not s:
            body.append("<w:p/>"); continue
        if s.startswith("# "):
            body.append(_docx_para(s[2:].strip(), bold=True)); continue
        if s.startswith("## "):
            body.append(_docx_para(s[3:].strip(), bold=True)); continue
        body.append(_docx_para(re.sub(r"^\s*[-*]\s+", "\u2022 ", s)))
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           + "".join(body) +
           '<w:sectPr><w:bidi/><w:pgSz w:w="11906" w:h="16838"/>'
           '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr>'
           '</w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", DOCX_CT)
        z.writestr("_rels/.rels", DOCX_RELS)
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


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
    if given in (".docx", ".doc") and ext in (".md", ".txt", ".rtf", ".json", ".html"):
        # The customer asked for Word. A real .docx keeps both promises: the extension is true and the file opens.
        return (stem or base) + ".docx", ""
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
    if n.lower().endswith(".doc"):
        # The bytes are a .docx zip. A file named .doc that contains a zip makes Word warn before it opens, and a
        # warning is the first thing a customer sees: the extension is a fact about the bytes, not a label.
        n = n[:-4] + ".docx"
        note = note or " Named .docx because the file is a real Word document, not the older .doc format."
    n = unique_in_goal(task_id, n)
    ctype = _ctype(n)
    if n.lower().endswith((".docx", ".doc")):
        data = docx_bytes(content)          # a real Word file from the text, not text wearing a Word extension
        ctype = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        note = note or " Built as a real .docx, so Word opens it and Arabic reads right to left."
    try:
        db.save_artefact_bytes(task_id, n, data, ctype)
    except Exception as e:
        return (f"Error: the file could not be kept where the owner can still open it after the next deploy "
                f"({type(e).__name__}: {e}). Nothing was recorded, so this task stays unproven until it is.")
    # Ask the store itself, before anything else says the file is safe. The read-back further down reads the disk
    # copy first, so it proves the disk and not the store: a write the store never took would still be reported as
    # "read back and checked", and the file would be gone at the next deploy. The disk is a cache; the store is the
    # copy that counts, and a file that is only on the disk is NOT delivered.
    if not db.has_artefact_bytes(task_id, n):
        return (f"Error: {n} was written but the office's store does not hold it, so the next deploy would erase it. "
                f"Treat the file as NOT delivered and say so in your reply; do not report the work as done.")
    p = path_for(task_id, n)
    try:
        os.makedirs(folder(task_id), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    except OSError:
        pass                                                # the disk is a cache; the store is the copy that counts
    # Proof, not an announcement: the file counts as written only when reading it back returns the same bytes.
    # "Wrote X (2502 bytes)" was printed for a .docx that the store did not hold, and the teammate then carried on
    # as if the work was delivered.
    back, _ct = read(task_id, n)
    if back is None or len(back) != len(data):
        return (f"Error: {n} was saved but could not be read back (expected {len(data)} bytes, read "
                f"{0 if back is None else len(back)}). Treat the file as NOT delivered, say so in your reply, and "
                f"try write_file again with a plain .md name if it repeats.")
    db.set_artefact(task_id, "file", n, n)
    return (f"Wrote {n} ({len(data)} bytes, read back and checked). The owner can open it from this task's card, "
            f"and this file is what makes the task provable." + note)


def read(task_id, name):
    """(bytes, content type) for the route, or (None, None) when there is nothing there.

    The disk first because it is local and free, the store second because a deploy empties the disk. A file
    recovered from the store is written back to disk, so only the first read after a deploy crosses the network."""
    # The name on the card is the name in the store. It used to be run through safe_name again on the way in,
    # which quietly rewrote it ("Research Small Caf- ..." became "Research-Small-Caf--..."), so a file that was
    # written and recorded answered "that file is not there". Only a name that could climb out of its folder is
    # refused, and it is refused rather than altered.
    name = str(name or "")
    if not name or os.path.basename(name) != name:
        return None, None
    p = path_for(task_id, name)
    if p and os.path.isfile(p):
        with open(p, "rb") as f:
            body = f.read()
        # A copy that only the disk holds is a file the next deploy takes away. Opening it is the moment to move it
        # into the store, so an old file is rescued instead of refused: the disk stays a cache, never the only copy.
        if not db.has_artefact_bytes(task_id, name):
            try:
                db.save_artefact_bytes(task_id, name, body, _ctype(p))
            except Exception:
                pass
        return body, _ctype(p)
    body, ctype = db.load_artefact_bytes(task_id, name)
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


def _share_secret():
    """The key that signs share links: random per install, kept in the office's own database.

    It used to be `config.TOKEN or "office"`. On a hosted office TOKEN is empty, so every share link in every
    workspace was signed with the literal word "office" - a key anyone can read in the source, which makes a link
    forgeable for any file whose task id is known. It is generated once, on first use, and never leaves the install."""
    import secrets
    row = db.q1("SELECT v FROM meta WHERE k='share_secret'") or {}
    got = (row.get("v") or "").strip()
    if got:
        return got
    fresh = secrets.token_urlsafe(32)
    try:
        db.meta_put("share_secret", fresh)
    except Exception:
        return config.TOKEN or fresh
    return fresh


def share_token(task_id, name, tenant=None):
    """A key that opens exactly one file without a session, so a deliverable can be sent on to the customer's client.

    The office's links were session-only: the owner could open their own file and anyone they forwarded it to got
    "that file is not there", which makes a deliverable that cannot be delivered. The key is an HMAC of the file's
    own path, so it cannot be guessed or widened to another file, and it stays the same across deploys."""
    import hashlib, hmac
    from . import tenancy
    secret = _share_secret().encode()
    tenant = tenant if tenant is not None else (tenancy.active() or "")
    return hmac.new(secret, f"{tenant}/{task_id}/{name}".encode(), hashlib.sha256).hexdigest()[:32]


def shared(task_id, name, token, tenant=None):
    """Whether a supplied key is this file's key, in this company."""
    import hmac
    return bool(token) and hmac.compare_digest(str(token), share_token(task_id, name, tenant))


def keep(task_id, name):
    """Move a file that only the disk holds into the store. True when the store holds it afterwards.

    Called from the read path, so an older file is rescued the first time anyone opens it rather than reported
    missing. A file that is in neither place answers "not there", which is the truth."""
    p = path_for(task_id, name)
    if not (p and os.path.isfile(p)):
        return False
    try:
        with open(p, "rb") as f:
            body = f.read()
        db.save_artefact_bytes(task_id, name, body, _ctype(p))
    except Exception:
        return False
    try:
        return db.has_artefact_bytes(task_id, name)
    except Exception:
        return False


def exists(task_id, name, stored=None):
    """Whether the owner can open this file right now - the question the board is supposed to be answering.

    `stored` is the set from db.stored_artefact_names(); a caller rendering many cards passes it once so the
    page costs one query instead of one per card."""
    name = str(name or "")
    if not name or os.path.basename(name) != name:
        return False
    # The store is the source of truth, and it is asked with the name the file was stored under. Passing the name
    # through safe_name again quietly rewrote it ("Research Small Caf- ..." became "Research-Small-Caf--..."), so the
    # store answered "no such file" about a file it was holding: the card told the owner their deliverable was gone
    # while its link opened it. read() had this fixed and exists() did not.
    if stored is not None:
        if (task_id, name) in stored: return True
    elif db.has_artefact_bytes(task_id, name):
        return True
    return keep(task_id, name)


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




