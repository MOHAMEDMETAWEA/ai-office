#!/usr/bin/env python3
"""RAG retrieval metrics from a JSONL file. Read-only, standard library only, no network access.

Each line:  {"query_id": "q1", "relevant": ["d1", "d4"], "retrieved": ["d4", "d9", "d1"], "gains": {"d1": 3, "d4": 1}}
  - relevant: ids of relevant documents/chunks. An empty list marks an UNANSWERABLE query (excluded from retrieval metrics, counted separately).
  - retrieved: ranked ids returned by the retriever (best first). Duplicates are removed, keeping the first occurrence.
  - gains: optional graded relevance (id -> number >= 0) used for nDCG. Without it, relevance is binary.
Usage:  python3 rag_metrics.py results.jsonl --k 1,3,5,10 [--bootstrap 1000] [--seed 7] [--worst 5]
"""
import argparse, json, math, random, statistics, sys


def dcg(gains):
    return sum(g / math.log2(i + 2) for i, g in enumerate(gains))


def dedupe(seq):
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x); out.append(x)
    return out


def per_query(rec, ks):
    gains = {str(k): float(v) for k, v in (rec.get("gains") or {}).items()}
    rel = {str(x) for x in (rec.get("relevant") or [])} | {d for d, g in gains.items() if g > 0}
    ret = dedupe(str(x) for x in (rec.get("retrieved") or []))
    gains = {**{d: 1.0 for d in rel}, **gains}
    first = next((i + 1 for i, d in enumerate(ret) if d in rel), None)
    out = {"mrr": 1.0 / first if first else 0.0, "first_rank": first, "n_rel": len(rel)}
    hits, ap = 0, 0.0
    for i, d in enumerate(ret):
        if d in rel:
            hits += 1; ap += hits / (i + 1)
    out["map"] = ap / len(rel) if rel else 0.0
    ideal_all = sorted((g for g in gains.values() if g > 0), reverse=True)
    for k in ks:
        top = ret[:k]; h = sum(1 for d in top if d in rel)
        out[f"hit@{k}"] = 1.0 if h else 0.0
        out[f"recall@{k}"] = h / len(rel) if rel else 0.0
        out[f"precision@{k}"] = h / k
        ideal = dcg(ideal_all[:k])
        out[f"ndcg@{k}"] = dcg([gains.get(d, 0.0) for d in top]) / ideal if ideal > 0 else 0.0
    return out


def ci(values, n_boot, rng):
    if len(values) < 2 or n_boot <= 0:
        return None
    means = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(n_boot))
    return means[int(0.025 * (n_boot - 1))], means[int(0.975 * (n_boot - 1))]


def load(path, lenient):
    recs, bad = [], []
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for no, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
                if not isinstance(r, dict) or not isinstance(r.get("retrieved"), list):
                    raise ValueError("needs an object with a 'retrieved' list")
                recs.append(r)
            except ValueError as e:
                bad.append((no, str(e)))
    if bad and not lenient:
        sys.exit("Invalid input at line %d: %s (use --lenient to skip bad lines)" % bad[0])
    return recs, bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file"); ap.add_argument("--k", default="1,3,5,10"); ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=7); ap.add_argument("--worst", type=int, default=5); ap.add_argument("--lenient", action="store_true")
    a = ap.parse_args(argv)
    try:
        ks = sorted({int(x) for x in a.k.split(",") if x.strip()})
        assert ks and ks[0] > 0
    except (ValueError, AssertionError):
        sys.exit("--k must be positive integers, e.g. 1,3,5,10")
    recs, bad = load(a.file, a.lenient)
    if not recs:
        sys.exit("No usable records found.")
    rng = random.Random(a.seed)
    scored, unanswerable = [], 0
    for i, r in enumerate(recs):
        m = per_query(r, ks)
        if m["n_rel"] == 0:
            unanswerable += 1; continue
        m["id"] = str(r.get("query_id", i + 1)); scored.append(m)
    print("# Retrieval evaluation\n")
    print(f"- Queries: {len(recs)} total, {len(scored)} evaluated, {unanswerable} unanswerable (no relevant docs), {len(bad)} skipped lines")
    if not scored:
        print("- Nothing to score: every query is unanswerable."); return 0
    if len(scored) < 30:
        print(f"- WARNING: only {len(scored)} evaluated queries. Treat differences below ~10 points as noise; aim for 100+.")
    keys = ["mrr", "map"] + [f"{m}@{k}" for k in ks for m in ("hit", "recall", "precision", "ndcg")]
    print("\n| Metric | Mean | 95% CI (bootstrap) |\n|---|---|---|")
    for key in keys:
        vals = [m[key] for m in scored]; c = ci(vals, a.bootstrap, rng)
        print(f"| {key} | {statistics.fmean(vals):.3f} | {'n/a' if c is None else f'{c[0]:.3f} - {c[1]:.3f}'} |")
    kmax = ks[-1]
    miss = [m for m in scored if m["first_rank"] is None or m["first_rank"] > kmax]
    ranks = [m["first_rank"] for m in scored if m["first_rank"]]
    print("\n## Diagnostics")
    print(f"- Miss rate (no relevant doc in top {kmax}): {len(miss) / len(scored):.1%}  -> a retrieval problem (chunking, embeddings, query rewriting, filters)")
    print(f"- Median rank of first relevant hit (when found): {statistics.median(ranks) if ranks else 'n/a'}")
    if 1 in ks:
        print(f"- Hit@1: {statistics.fmean(m['hit@1'] for m in scored):.1%}  | Hit@{kmax}: {statistics.fmean(m[f'hit@{kmax}'] for m in scored):.1%}  -> a big gap suggests adding or tuning a reranker")
    worst = sorted(scored, key=lambda m: (m[f"recall@{kmax}"], -(m["first_rank"] or 10 ** 9)))[: a.worst]
    print(f"\n## Worst {len(worst)} queries (inspect these first)")
    for m in worst:
        print(f"- {m['id']}: recall@{kmax}={m[f'recall@{kmax}']:.2f}, first relevant rank={m['first_rank'] or 'not retrieved'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
