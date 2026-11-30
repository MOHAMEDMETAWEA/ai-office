"""Local calendar + mailbox providers (JSON files). Same interface a Google/Gmail adapter would implement.
Safety by design: replies can only go to the original sender of an existing email (no arbitrary recipients)."""
import json, os, threading, uuid
from datetime import datetime, timedelta
from pathlib import Path
from . import config

_lock = threading.RLock()

def _path(name):
    p = Path(config.DATA_DIR); p.mkdir(parents=True, exist_ok=True); return p / name

def _load(name, default):
    f = _path(name)
    return json.loads(f.read_text("utf8")) if f.exists() else default

def _save(name, data):
    f = _path(name); tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), "utf8"); os.replace(tmp, f)

def _dt(s):
    try: return datetime.fromisoformat(s)
    except (ValueError, TypeError): raise ValueError(f"invalid datetime '{s}' (use YYYY-MM-DDTHH:MM)")

class Calendar:
    def list(self, start, end):
        a, b = _dt(start), _dt(end)
        with _lock:
            ev = [e for e in _load("calendar.json", []) if _dt(e["start"]) < b and _dt(e["end"]) > a]
        return sorted(ev, key=lambda e: e["start"])

    def validate(self, title, start, end):
        if not title or len(title) > 200: raise ValueError("title required (<=200 chars)")
        if _dt(end) <= _dt(start): raise ValueError("end must be after start")

    def create(self, title, start, end, attendees=None):
        self.validate(title, start, end)
        with _lock:
            evs = _load("calendar.json", [])
            for e in evs:
                if _dt(e["start"]) < _dt(end) and _dt(e["end"]) > _dt(start):
                    raise ValueError(f"conflicts with '{e['title']}' ({e['start']}–{e['end']})")
            ev = {"id": "ev_" + uuid.uuid4().hex[:8], "title": title, "start": start, "end": end, "attendees": attendees or []}
            evs.append(ev); _save("calendar.json", evs)
        return ev

class Mailbox:
    def search(self, query="", limit=10):
        w = (query or "").lower().split()
        with _lock: ms = _load("mailbox.json", {}).get("messages", [])
        hit = [m for m in ms if all(t in (m["from"] + m["subject"] + m["body"]).lower() for t in w)]
        return sorted(hit, key=lambda m: m["date"], reverse=True)[:limit]

    def read(self, mid):
        with _lock: ms = _load("mailbox.json", {}).get("messages", [])
        m = next((m for m in ms if m["id"] == mid), None)
        if not m: raise ValueError(f"unknown email '{mid}'")
        return m

    def draft(self, reply_to_id, body):
        orig = self.read(reply_to_id)
        if not body or len(body) > 5000: raise ValueError("body required (<=5000 chars)")
        with _lock:
            box = _load("mailbox.json", {})
            d = {"id": "dr_" + uuid.uuid4().hex[:8], "to": orig["from"], "subject": "Re: " + orig["subject"], "body": body, "status": "draft"}
            box.setdefault("drafts", []).append(d); _save("mailbox.json", box)
        return d

    def get_draft(self, did):
        with _lock: ds = _load("mailbox.json", {}).get("drafts", [])
        d = next((d for d in ds if d["id"] == did), None)
        if not d: raise ValueError(f"unknown draft '{did}'")
        return d

    def send(self, did):
        with _lock:
            box = _load("mailbox.json", {})
            d = next((d for d in box.get("drafts", []) if d["id"] == did), None)
            if not d or d["status"] != "draft": raise ValueError("draft not found or already sent")
            d["status"] = "sent"; box.setdefault("outbox", []).append({**d, "sent_at": datetime.now().isoformat(timespec="seconds")})
            _save("mailbox.json", box)
        return d  # local provider: "sending" = moving to outbox. A real adapter would call SMTP/Gmail here.

_cal, _mail = Calendar(), Mailbox()
def calendar(): return _cal
def mailbox(): return _mail

def seed_demo():
    if not _path("calendar.json").exists():
        t = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(days=1, hours=1)
        f = lambda d: d.isoformat(timespec="minutes")
        _save("calendar.json", [
            {"id": "ev_demo1", "title": "Team sync", "start": f(t), "end": f(t + timedelta(hours=1)), "attendees": []},
            {"id": "ev_demo2", "title": "Ad performance review", "start": f(t + timedelta(hours=3)), "end": f(t + timedelta(hours=4)), "attendees": []}])
    if not _path("mailbox.json").exists():
        _save("mailbox.json", {"messages": [
            {"id": "em_1", "from": "partner@example.com", "subject": "Campaign timeline", "date": "2026-11-28T09:10",
             "body": "Hi, can we confirm the launch date for next month? Please reply with your availability."},
            {"id": "em_2", "from": "billing@example.com", "subject": "Invoice 1042", "date": "2026-11-27T15:00",
             "body": "Your invoice is attached. Payment due in 14 days."}], "drafts": [], "outbox": []})
