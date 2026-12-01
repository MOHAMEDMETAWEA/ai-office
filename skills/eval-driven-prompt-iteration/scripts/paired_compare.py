#!/usr/bin/env python3
"""Compare two prompt/model variants on the SAME examples. Read-only, standard library only, no network access.

Input option 1 (inline):   --a 1,0,1,1 --b 1,1,1,1            (same order, one score per example)
Input option 2 (JSONL):    --file scores.jsonl                 lines like {"id": "q1", "a": 0.7, "b": 0.9}  (keys configurable with --key-a/--key-b)
Scores: numbers where higher is better (use --lower-is-better for cost/latency). Pass/fail scores should be 1/0.
Reports: mean difference with a bootstrap 95% CI, a paired sign-flip permutation test (exact for small n), win/tie/loss, effect size,
and for 0/1 scores the exact McNemar test. It also says whether the sample is large enough to conclude anything.
"""
import argparse, json, math, random, statistics, sys


def parse_list(s):
    try:
        return [float(x) for x in s.split(",") if x.strip() != ""]
    except ValueError:
        sys.exit("--a/--b must be comma-separated numbers")


def load_file(path, ka, kb):
    a, b = [], []
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for no, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line); a.append(float(r[ka])); b.append(float(r[kb]))
            except (ValueError, KeyError, TypeError):
                sys.exit(f"Line {no}: need JSON with numeric '{ka}' and '{kb}'")
    return a, b


def perm_pvalue(d, rng, n_perm):
    nz = [x for x in d if x != 0]
    if not nz:
        return 1.0, "exact"
    obs, m, eps = abs(sum(nz)), len(nz), 1e-12
    if m <= 14:
        cnt = 0
        for mask in range(1 << m):
            s = sum(x if (mask >> i) & 1 else -x for i, x in enumerate(nz))
            cnt += abs(s) >= obs - eps
        return cnt / (1 << m), "exact"
    cnt = 0
    for _ in range(n_perm):
        s = sum(x if rng.random() < 0.5 else -x for x in nz)
        cnt += abs(s) >= obs - eps
    return (cnt + 1) / (n_perm + 1), f"Monte Carlo ({n_perm} shuffles)"


def mcnemar_exact(n01, n10):
    n = n01 + n10
    if n == 0:
        return 1.0
    k = min(n01, n10)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--a"); p.add_argument("--b"); p.add_argument("--file"); p.add_argument("--key-a", default="a"); p.add_argument("--key-b", default="b")
    p.add_argument("--lower-is-better", action="store_true"); p.add_argument("--seed", type=int, default=1)
    p.add_argument("--boot", type=int, default=10000); p.add_argument("--perm", type=int, default=20000)
    x = p.parse_args(argv)
    if x.file:
        a, b = load_file(x.file, x.key_a, x.key_b)
    elif x.a is not None and x.b is not None:
        a, b = parse_list(x.a), parse_list(x.b)
    else:
        sys.exit("Provide --a and --b, or --file")
    if len(a) != len(b):
        sys.exit(f"Different lengths: A has {len(a)}, B has {len(b)}. Scores must be paired per example.")
    n = len(a)
    if n < 2:
        sys.exit("Need at least 2 paired examples.")
    sign = -1.0 if x.lower_is_better else 1.0
    d = [sign * (bi - ai) for ai, bi in zip(a, b)]           # positive = B better
    rng = random.Random(x.seed)
    mean_d = statistics.fmean(d)
    boots = sorted(statistics.fmean(rng.choices(d, k=n)) for _ in range(x.boot))
    lo, hi = boots[int(0.025 * (x.boot - 1))], boots[int(0.975 * (x.boot - 1))]
    p_val, method = perm_pvalue(d, rng, x.perm)
    wins, losses, ties = sum(v > 0 for v in d), sum(v < 0 for v in d), sum(v == 0 for v in d)
    sd = statistics.stdev(d)
    dz = mean_d / sd if sd > 0 else None
    print("# Paired comparison (B vs A)\n")
    print(f"- Examples: {n} | mean A = {statistics.fmean(a):.4f} | mean B = {statistics.fmean(b):.4f}" + (" | lower is better" if x.lower_is_better else ""))
    print(f"- Improvement of B over A (mean): {mean_d:+.4f}  | 95% bootstrap CI: [{lo:+.4f}, {hi:+.4f}]")
    print(f"- B wins {wins}, A wins {losses}, ties {ties}")
    print(f"- Permutation test p-value: {p_val:.4f} ({method})")
    print(f"- Effect size (paired Cohen's dz): {'n/a' if dz is None else f'{dz:.2f}'}")
    if all(v in (0.0, 1.0) for v in a + b):
        n10 = sum(1 for ai, bi in zip(a, b) if ai == 1 and bi == 0); n01 = sum(1 for ai, bi in zip(a, b) if ai == 0 and bi == 1)
        print(f"- Pass/fail data: B fixed {n01} cases, B broke {n10} cases | exact McNemar p = {mcnemar_exact(n01, n10):.4f}")
    if mean_d != 0 and sd > 0:
        print(f"- Rough sample size to detect a difference of this size reliably (80% power, 5% level): about {math.ceil(7.85 * sd * sd / (mean_d * mean_d))} examples")
    print("\n## Verdict")
    if n < 20:
        print(f"Too few examples (n={n}). Treat this as a hint, not a result. Collect at least 50-100 paired examples.")
    elif lo > 0 and p_val < 0.05:
        print("B is better than A. The interval excludes zero and the test agrees. Check cost, latency and slices before shipping.")
    elif hi < 0 and p_val < 0.05:
        print("B is WORSE than A. The interval excludes zero and the test agrees. Do not ship B.")
    else:
        print("No reliable difference. Either the change does not matter, or you need more examples. Do not claim an improvement.")
    if losses and wins:
        print(f"\nNote: B also lost {losses} example(s). Inspect those losses; an average gain can hide a regression on an important slice.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
