#!/usr/bin/env python3
"""Profile a CSV file for data-quality problems. Read-only, standard library only, no network access.
Usage:  python3 profile_csv.py data.csv [--target COLUMN] [--delimiter ,] [--max-rows 1000000] [--top 5]
Reports per-column type, missing rate, uniqueness, numeric summary and outliers, plus dataset-level findings sorted by severity:
ragged rows, duplicate rows, constant and ID-like columns, mixed types, padded/inconsistent-case text, impossible negatives,
PII-like patterns (emails, phone numbers), and, with --target, possible target leakage and class imbalance.
"""
import argparse, csv, math, random, re, statistics, sys
from collections import Counter, defaultdict

MISSING = {"", "na", "n/a", "nan", "null", "none", "nil", "-", "--", "?"}
BOOL = {"true", "false", "yes", "no", "t", "f", "y", "n"}
INT_RE = re.compile(r"^[+-]?\d+$")
FLOAT_RE = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?)?")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(\+?\d[\d ()-]{7,}\d)(?!\d)")
NONNEG_WORDS = ("age", "price", "amount", "qty", "quantity", "count", "salary", "cost", "weight", "height", "distance", "duration")
CAP_DISTINCT, CAP_SAMPLE = 10000, 100000


def kind(v):
    s = v.strip()
    if s.lower() in MISSING:
        return "missing"
    if INT_RE.match(s):
        return "int"
    if FLOAT_RE.match(s):
        return "float"
    if s.lower() in BOOL:
        return "bool"
    if DATE_RE.match(s):
        return "date"
    return "text"


class Col:
    def __init__(self, name, rng):
        self.name, self.rng = name, rng
        self.kinds, self.counter, self.overflow = Counter(), Counter(), False
        self.nums, self.seen_nums = [], 0
        self.padded = self.pii_email = self.pii_phone = self.n = 0
        self.neg = 0

    def add(self, raw):
        self.n += 1
        k = kind(raw)
        self.kinds[k] += 1
        if k == "missing":
            return
        s = raw.strip()
        if raw != s:
            self.padded += 1
        if k in ("int", "float"):
            x = float(s)
            if math.isfinite(x):
                self.seen_nums += 1
                if len(self.nums) < CAP_SAMPLE:
                    self.nums.append(x)
                else:
                    j = self.rng.randrange(self.seen_nums)
                    if j < CAP_SAMPLE:
                        self.nums[j] = x
                if x < 0:
                    self.neg += 1
        if k == "text":
            if EMAIL_RE.search(s): self.pii_email += 1
            elif PHONE_RE.search(s): self.pii_phone += 1
        if s in self.counter or len(self.counter) < CAP_DISTINCT:
            self.counter[s] += 1
        else:
            self.overflow = True

    @property
    def non_missing(self): return self.n - self.kinds["missing"]

    def dominant(self):
        k = self.kinds
        groups = {"num": k["int"] + k["float"], "bool": k["bool"], "date": k["date"], "text": k["text"]}
        if not any(groups.values()): return "empty"
        best = max(groups.values())
        winner = "text" if groups["text"] == best else next(g for g, v in groups.items() if v == best)   # ties: be conservative, call it text
        return ("float" if k["float"] else "int") if winner == "num" else winner


def quantile(sorted_v, q):
    if not sorted_v: return float("nan")
    pos = (len(sorted_v) - 1) * q; lo = int(pos); hi = min(lo + 1, len(sorted_v) - 1)
    return sorted_v[lo] + (sorted_v[hi] - sorted_v[lo]) * (pos - lo)


def pearson(xs, ys):
    n = len(xs)
    if n < 3: return None
    mx, my = sum(xs) / n, sum(ys) / n
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs)); sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0: return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file"); ap.add_argument("--target"); ap.add_argument("--delimiter"); ap.add_argument("--max-rows", type=int, default=1000000); ap.add_argument("--top", type=int, default=5)
    a = ap.parse_args(argv)
    rng = random.Random(0)
    try:
        f = sys.stdin if a.file == "-" else open(a.file, newline="", encoding="utf-8-sig", errors="replace")
    except OSError as e:
        sys.exit(f"Cannot open file: {e}")
    with f:
        data = f.read(8 * 1024 * 1024) if a.file == "-" else None
        head = data[:4096] if data is not None else f.read(4096)
        if data is None: f.seek(0)
        delim = a.delimiter
        if not delim:
            try: delim = csv.Sniffer().sniff(head, delimiters=",;\t|").delimiter
            except csv.Error: delim = ","
        reader = csv.reader(data.splitlines(True) if data is not None else f, delimiter=delim)
        try:
            header = next(reader)
        except StopIteration:
            sys.exit("The file is empty.")
        header = [h.strip() or f"column_{i + 1}" for i, h in enumerate(header)]
        dup_names = [h for h, c in Counter(header).items() if c > 1]
        cols = [Col(h, rng) for h in header]
        rows = ragged = dup_rows = 0
        seen_rows = set()
        tgt_i = header.index(a.target) if a.target in header else None
        if a.target and tgt_i is None:
            sys.exit(f"--target '{a.target}' not found. Columns: {', '.join(header)}")
        pairs = defaultdict(lambda: defaultdict(Counter)) if tgt_i is not None else None
        for row in reader:
            if not row or all(not c.strip() for c in row): continue
            rows += 1
            if rows > a.max_rows: rows -= 1; break
            if len(row) != len(header):
                ragged += 1; row = (row + [""] * len(header))[: len(header)]
            h = hash(tuple(row))
            if h in seen_rows: dup_rows += 1
            elif len(seen_rows) < 2_000_000: seen_rows.add(h)
            for i, c in enumerate(cols): c.add(row[i])
            if pairs is not None:
                t = row[tgt_i].strip()
                for i in range(len(header)):
                    if i != tgt_i and len(pairs[i]) < CAP_DISTINCT: pairs[i][row[i].strip()][t] += 1
    if rows == 0:
        sys.exit("The file has a header but no data rows.")
    findings = []
    def add(sev, col, msg): findings.append(({"HIGH": 0, "MEDIUM": 1, "LOW": 2}[sev], sev, col, msg))
    if ragged: add("HIGH" if ragged / rows > 0.01 else "MEDIUM", "-", f"{ragged} rows ({ragged / rows:.1%}) have a different number of fields than the header (padded/truncated for profiling)")
    if dup_rows: add("MEDIUM" if dup_rows / rows > 0.01 else "LOW", "-", f"{dup_rows} fully duplicated rows ({dup_rows / rows:.1%})")
    if dup_names: add("HIGH", "-", f"duplicate column names: {', '.join(dup_names)}")
    lines = [f"# Data profile: {a.file}\n", f"- Rows: {rows:,} | Columns: {len(cols)} | Delimiter: {delim!r}" + (f" | Target: {a.target}" if a.target else "") + (" | (truncated at --max-rows)" if rows >= a.max_rows else ""), ""]
    lines += ["| Column | Type | Missing | Unique | Summary |", "|---|---|---|---|---|"]
    for i, c in enumerate(cols):
        t = c.dominant(); miss = c.kinds["missing"] / c.n if c.n else 0; uniq = len(c.counter)
        uniq_s = f">{CAP_DISTINCT}" if c.overflow else str(uniq)
        summ = ""
        if t in ("int", "float") and c.nums:
            v = sorted(c.nums); q1, q3 = quantile(v, .25), quantile(v, .75); iqr = q3 - q1
            mean = statistics.fmean(v); sd = statistics.pstdev(v) if len(v) > 1 else 0
            out = sum(1 for x in v if iqr > 0 and (x < q1 - 1.5 * iqr or x > q3 + 1.5 * iqr)); extreme = sum(1 for x in v if iqr > 0 and (x < q1 - 3 * iqr or x > q3 + 3 * iqr))
            summ = f"min {v[0]:.6g}, median {quantile(v, .5):.6g}, max {v[-1]:.6g}, mean {mean:.6g}, sd {sd:.4g}"
            if out: summ += f"; {out} IQR outliers ({extreme} extreme)"
            if out / len(v) > 0.05: add("MEDIUM", c.name, f"{out / len(v):.1%} of values are IQR outliers: check units, entry errors or a heavy-tailed distribution")
            if c.neg and any(w in c.name.lower() for w in NONNEG_WORDS): add("HIGH", c.name, f"{c.neg} negative values in a column that normally cannot be negative")
        else:
            top = ", ".join(f"{k[:20]!r}x{n}" for k, n in c.counter.most_common(a.top))
            summ = f"top: {top}" if top else ""
        lines.append(f"| {c.name} | {t} | {miss:.1%} | {uniq_s} | {summ} |")
        if c.non_missing == 0: add("HIGH", c.name, "column is entirely empty")
        elif miss > 0.5: add("HIGH", c.name, f"{miss:.0%} missing")
        elif miss > 0.2: add("MEDIUM", c.name, f"{miss:.0%} missing")
        elif miss > 0: add("LOW", c.name, f"{miss:.1%} missing")
        if c.non_missing and uniq == 1 and not c.overflow: add("MEDIUM", c.name, "constant column (one distinct value): carries no information")
        if rows > 20 and c.non_missing and not c.overflow and uniq / c.non_missing >= 0.95 and t in ("int", "text"): add("LOW", c.name, "ID-like (nearly all values unique): exclude from model features, but check it is a valid key")
        mixed = {k: v for k, v in c.kinds.items() if k not in ("missing",) and v}
        if len(mixed) > 1 and not (set(mixed) <= {"int", "float"}):
            minority = sorted(mixed.items(), key=lambda kv: kv[1])[:-1]
            share = sum(v for _, v in minority) / c.non_missing
            if share >= 0.01: add("MEDIUM", c.name, f"mixed value types {dict(mixed)}: parsing or entry problem")
        if c.padded: add("LOW", c.name, f"{c.padded} values have leading/trailing spaces")
        if t == "text" and not c.overflow:
            groups = defaultdict(set)
            for v in c.counter: groups[re.sub(r"\s+", " ", v.strip().lower())].add(v)
            bad = [g for g in groups.values() if len(g) > 1]
            if bad: add("MEDIUM", c.name, f"{len(bad)} categories differ only by case/spacing, e.g. {sorted(bad[0])[:3]}")
        if c.pii_email: add("HIGH", c.name, f"{c.pii_email} values look like email addresses: personal data, check consent/masking before sharing or training")
        if c.pii_phone: add("MEDIUM", c.name, f"{c.pii_phone} values look like phone numbers: possible personal data")
        if pairs is not None and i != tgt_i and c.non_missing:
            groups = pairs[i]
            if c.dominant() in ("int", "float") and cols[tgt_i].dominant() in ("int", "float") and c.nums and cols[tgt_i].nums and len(c.nums) == len(cols[tgt_i].nums):
                r = pearson(c.nums, cols[tgt_i].nums)
                if r is not None and abs(r) > 0.95: add("HIGH", c.name, f"correlation with target {r:+.2f}: possible leakage (is this column known BEFORE the prediction is made?)")
            elif len(groups) >= 2 and not (uniq / max(c.non_missing, 1) >= 0.5):
                pure = sum(max(t.values()) for t in groups.values()) / sum(sum(t.values()) for t in groups.values())
                if pure >= 0.99 and len(groups) >= 2: add("HIGH", c.name, "each value maps to (almost) one target value: possible leakage or a duplicate of the label")
    if tgt_i is not None:
        tc = cols[tgt_i]
        if tc.dominant() in ("text", "bool", "int") and len(tc.counter) <= 20 and tc.non_missing:
            dist = tc.counter.most_common(); ratio = dist[0][1] / dist[-1][1] if dist[-1][1] else float("inf")
            lines += ["", "## Target distribution", ", ".join(f"{k}: {n} ({n / tc.non_missing:.1%})" for k, n in dist)]
            if ratio >= 10 and len(dist) > 1: add("MEDIUM", a.target, f"class imbalance {ratio:.0f}:1: use stratified splits and metrics such as PR-AUC / per-class recall, not accuracy")
            for k, n in dist:
                if n < 30 and len(dist) > 1: add("MEDIUM", a.target, f"class {k!r} has only {n} examples: too few to learn or evaluate reliably")
        if tc.kinds["missing"]: add("HIGH", a.target, f"{tc.kinds['missing']} rows have no label")
    lines += ["", "## Findings (most severe first)"]
    if not findings: lines.append("- No problems detected by these checks. This does not prove the data is clean: also check provenance, label quality and train/test overlap manually.")
    for _, sev, col, msg in sorted(findings, key=lambda x: (x[0], x[2])): lines.append(f"- **{sev}** [{col}] {msg}")
    lines += ["", "## Not checked by this script", "- Whether values are TRUE (only that they are well-formed), train/test overlap, time-based leakage, label correctness, bias across groups, and referential integrity between tables."]
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
