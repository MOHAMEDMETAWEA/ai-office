#!/usr/bin/env python3
"""Summarise application logs into message templates, error bursts and 'new since' signals. Read-only, standard library only, no network access.
Usage:  python3 log_summarizer.py app.log [more.log ...] [--top 15] [--bucket 60] [--new-fraction 0.2] [--min-level WARN] [--year 2026]
        cat app.log | python3 log_summarizer.py -
Understands ISO-8601 timestamps (2026-12-01T10:22:33.123Z, 2026-12-01 10:22:33,123) and syslog style (Dec  1 10:22:33).
Lines without a timestamp are treated as continuation lines (stack traces) of the previous entry.
"""
import argparse, re, sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

ISO = re.compile(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:[.,](\d{1,6}))?\s*(Z|[+-]\d{2}:?\d{2})?")
SYSLOG = re.compile(r"^([A-Z][a-z]{2})\s+(\d{1,2})\s+(\d{2}:\d{2}:\d{2})")
LEVEL = re.compile(r"\b(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ERR|CRITICAL|FATAL|SEVERE)\b")
RANK = {"TRACE": 0, "DEBUG": 1, "INFO": 2, "NOTICE": 2, "UNKNOWN": 2, "WARN": 3, "WARNING": 3, "ERROR": 4, "ERR": 4, "SEVERE": 4, "CRITICAL": 5, "FATAL": 5}
CANON = {"WARNING": "WARN", "ERR": "ERROR", "SEVERE": "ERROR", "NOTICE": "INFO"}
MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
EXC = re.compile(r"\b([A-Za-z_][\w.]*(?:Error|Exception|Timeout|Refused|Failure|Panic))\b")
SUBS = [(re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<uuid>"),
        (re.compile(r"https?://\S+"), "<url>"), (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "<email>"),
        (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"), "<ip>"), (re.compile(r"\b0x[0-9a-fA-F]+\b|\b[0-9a-fA-F]{12,}\b"), "<hex>"),
        (re.compile(r"\"[^\"]*\"|'[^']*'"), "<str>"), (re.compile(r"(?<![A-Za-z_])\d+(?:\.\d+)?"), "<n>")]
MAX_TEMPLATES = 20000


def parse_ts(line, year):
    m = ISO.search(line[:60])
    if m:
        d, t, frac, tz = m.groups()
        try:
            dt = datetime.fromisoformat(f"{d}T{t}")
        except ValueError:
            return None, line
        if frac: dt = dt.replace(microsecond=int(frac.ljust(6, "0")[:6]))
        if tz and tz != "Z":
            sign = 1 if tz[0] == "+" else -1; hh, mm = int(tz[1:3]), int(tz[-2:])
            dt = dt - sign * timedelta(hours=hh, minutes=mm)
        return dt, line[m.end():]
    m = SYSLOG.match(line)
    if m and m.group(1) in MONTHS:
        try:
            h, mi, s = map(int, m.group(3).split(":"))
            return datetime(year, MONTHS[m.group(1)], int(m.group(2)), h, mi, s), line[m.end():]
        except ValueError:
            return None, line
    return None, line


def template(msg):
    for rx, rep in SUBS: msg = rx.sub(rep, msg)
    return re.sub(r"\s+", " ", msg).strip()[:200]


class Stat:
    __slots__ = ("count", "first", "last", "levels", "sample")
    def __init__(self): self.count, self.first, self.last, self.levels, self.sample = 0, None, None, Counter(), ""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+"); ap.add_argument("--top", type=int, default=15); ap.add_argument("--bucket", type=int, default=60)
    ap.add_argument("--new-fraction", type=float, default=0.2); ap.add_argument("--min-level", default="INFO", choices=sorted(set(CANON.get(k, k) for k in RANK)))
    ap.add_argument("--year", type=int, default=datetime.now(timezone.utc).year)
    a = ap.parse_args(argv)
    stats, levels, exc, buckets = defaultdict(Stat), Counter(), Counter(), Counter()
    total = parsed = overflow = 0
    t_min = t_max = None
    prev = None
    min_rank = RANK[a.min_level]
    for path in a.files:
        try:
            f = sys.stdin if path == "-" else open(path, encoding="utf-8", errors="replace")
        except OSError as e:
            sys.exit(f"Cannot open {path}: {e}")
        with f:
            for line in f:
                line = line.rstrip("\n")
                if not line.strip(): continue
                total += 1
                ts, rest = parse_ts(line, a.year)
                if ts is None:
                    if prev is not None:
                        for m in EXC.finditer(line): exc[m.group(1)] += 1
                    continue
                parsed += 1
                lv = LEVEL.search(rest); lvl = CANON.get(lv.group(1), lv.group(1)) if lv else "UNKNOWN"
                levels[lvl] += 1
                for m in EXC.finditer(rest): exc[m.group(1)] += 1
                t_min = ts if t_min is None or ts < t_min else t_min; t_max = ts if t_max is None or ts > t_max else t_max
                prev = ts
                if RANK[lvl] < min_rank: continue
                body = rest[lv.end():] if lv else rest
                tpl = template(body.strip(" :-[]"))
                if tpl not in stats and len(stats) >= MAX_TEMPLATES: overflow += 1; continue
                s = stats[tpl]; s.count += 1; s.levels[lvl] += 1
                s.first = ts if s.first is None or ts < s.first else s.first; s.last = ts if s.last is None or ts > s.last else s.last
                if not s.sample: s.sample = line[:220]
                if RANK[lvl] >= 4: buckets[int((ts - datetime(1970, 1, 1)).total_seconds()) // a.bucket] += 1
    if total == 0: sys.exit("No log lines read.")
    print("# Log summary\n")
    print(f"- Lines: {total:,} | with a recognised timestamp: {parsed:,} ({parsed / total:.0%})")
    if parsed / total < 0.5: print("- WARNING: most lines have no recognised timestamp; time-based sections may be incomplete.")
    if t_min: print(f"- Time window: {t_min.isoformat(sep=' ')} -> {t_max.isoformat(sep=' ')} (UTC if offsets were present, else as written)")
    print("- Levels: " + ", ".join(f"{k} {v:,}" for k, v in sorted(levels.items(), key=lambda kv: -RANK[kv[0]])))
    if overflow: print(f"- Note: {overflow} entries not grouped (template limit reached)")
    top = sorted(stats.items(), key=lambda kv: -kv[1].count)[: a.top]
    print(f"\n## Most frequent message templates (level >= {a.min_level})")
    for tpl, s in top:
        lv = max(s.levels, key=lambda k: RANK[k])
        print(f"- {s.count:,}x [{lv}] {tpl}\n    first {s.first:%H:%M:%S} last {s.last:%H:%M:%S}")
    errs = sorted(((t, s) for t, s in stats.items() if max(s.levels, key=lambda k: RANK[k]) in ("ERROR", "CRITICAL", "FATAL")), key=lambda kv: -kv[1].count)[: a.top]
    print("\n## Top errors")
    for tpl, s in errs: print(f"- {s.count:,}x {tpl}\n    sample: {s.sample}")
    if not errs: print("- none at ERROR or above")
    if t_min and t_max and t_max > t_min:
        cut = t_min + (t_max - t_min) * (1 - a.new_fraction)
        new = sorted(((t, s) for t, s in stats.items() if s.first >= cut and RANK[max(s.levels, key=lambda k: RANK[k])] >= 3), key=lambda kv: kv[1].first)[: a.top]
        print(f"\n## New in the last {a.new_fraction:.0%} of the window (first seen after {cut:%Y-%m-%d %H:%M:%S}, WARN or above)")
        for tpl, s in new: print(f"- first {s.first:%H:%M:%S}, {s.count:,}x: {tpl}")
        if not new: print("- none")
    if buckets:
        print(f"\n## Error bursts (ERROR+ per {a.bucket}s bucket, top 5)")
        peak = max(buckets.values())
        for b, n in sorted(buckets.items(), key=lambda kv: -kv[1])[:5]:
            when = datetime(1970, 1, 1) + timedelta(seconds=b * a.bucket)
            print(f"- {when:%Y-%m-%d %H:%M:%S}  {n:>6,}  {'#' * max(1, round(30 * n / peak))}")
    if exc:
        print("\n## Exception / failure names seen")
        print(", ".join(f"{k} x{v}" for k, v in exc.most_common(10)))
    print("\n## Next steps\n- Find what changed just before the first burst or the first NEW template (deploy, config, flag, dependency, traffic, data).\n- Pick one request/trace id from a top error and read its full timeline across services.\n- Treat template counts as symptoms: the first error in time is more likely the cause than the most frequent one.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
