"""Event bus: in-process pub/sub + ring buffer for replay. The server bridges it to SSE."""
import threading, time
from collections import deque

_subs: list = []
_buf: deque = deque(maxlen=200)
_lock = threading.Lock()
_seq = 0

def subscribe(fn):
    with _lock: _subs.append(fn)
def unsubscribe(fn):
    with _lock:
        if fn in _subs: _subs.remove(fn)
def clear():
    with _lock: _subs.clear(); _buf.clear()
def recent():
    with _lock: return list(_buf)

def emit(type_: str, **data):
    global _seq
    with _lock:
        _seq += 1
        ev = {"id": _seq, "type": type_, "ts": time.time(), **data}
        _buf.append(ev)
        targets = list(_subs)
    for fn in targets:
        try: fn(ev)
        except Exception: pass      # a broken subscriber must never break an agent run
    return ev
