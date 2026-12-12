"""Event bus: in-process pub/sub + ring buffer for replay. The server bridges it to SSE.

Every event carries the company it belongs to, and a subscriber asking for one company is only ever handed
that company's events. An event emitted where no company is known goes to no scoped subscriber at all:
an unattributable event on a stream that carries other people's work fails closed, not open."""
import threading, time
from collections import deque

ANY = object()               # in-process subscribers (the CLI, tests): no tenant scoping
_subs: list = []             # (fn, tenant_id)
_buf: deque = deque(maxlen=200)
_lock = threading.Lock()
_seq = 0

def _tenant():
    try:
        from . import tenancy
        return tenancy.active()
    except Exception:
        return None

def subscribe(fn, tenant_id=ANY):
    with _lock: _subs.append((fn, tenant_id))
def unsubscribe(fn):
    with _lock: _subs[:] = [(f, t) for (f, t) in _subs if f is not fn]
def clear():
    with _lock: _subs.clear(); _buf.clear()

def _visible(ev, tenant_id):
    if tenant_id is ANY: return True
    mine = ev.get("tenant")
    return mine is not None and mine == tenant_id      # fail closed on an event with no company

def recent(tenant_id=ANY):
    with _lock: return [e for e in _buf if _visible(e, tenant_id)]

def emit(type_: str, **data):
    global _seq
    with _lock:
        _seq += 1
        ev = {"id": _seq, "type": type_, "ts": time.time(), "tenant": _tenant(), **data}
        _buf.append(ev)
        targets = list(_subs)
    for fn, tenant_id in targets:
        if not _visible(ev, tenant_id): continue
        try: fn(ev)
        except Exception: pass      # a broken subscriber must never break an agent run
    return ev
