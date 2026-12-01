#!/usr/bin/env python3
"""LLM monthly cost model with optimisation scenarios. Pure arithmetic: standard library only, no network access.
YOU supply prices (per million tokens): they change often, so nothing is built in. `--sample` prints an example config with ILLUSTRATIVE numbers.

Usage:  python3 cost_model.py --sample > cfg.json   then   python3 cost_model.py cfg.json
Config keys (required): requests_per_month, avg_input_tokens, avg_output_tokens, price_in_per_mtok, price_out_per_mtok
Optional: retry_rate, retry_rate_target, input_reduction, output_reduction (fractions 0-1),
  cache {cacheable_fraction_of_input, hit_rate, read_price_per_mtok, write_price_per_mtok},
  routing {cheap_share, cheap_price_in_per_mtok, cheap_price_out_per_mtok},
  batch {share, discount}, finetune {one_time_cost, monthly_extra, price_in_per_mtok, price_out_per_mtok}
Scenario effects are estimates: measure quality after each lever with your own eval set.
"""
import json, sys

SAMPLE = {
    "requests_per_month": 500000, "avg_input_tokens": 3000, "avg_output_tokens": 400,
    "price_in_per_mtok": 3.0, "price_out_per_mtok": 15.0, "retry_rate": 0.04, "retry_rate_target": 0.01,
    "input_reduction": 0.15, "output_reduction": 0.2,
    "cache": {"cacheable_fraction_of_input": 0.7, "hit_rate": 0.8, "read_price_per_mtok": 0.3, "write_price_per_mtok": 3.75},
    "routing": {"cheap_share": 0.5, "cheap_price_in_per_mtok": 0.25, "cheap_price_out_per_mtok": 1.25},
    "batch": {"share": 0.2, "discount": 0.5},
    "finetune": {"one_time_cost": 4000, "monthly_extra": 100, "price_in_per_mtok": 0.5, "price_out_per_mtok": 2.0},
    "_note": "ILLUSTRATIVE prices only. Replace every price with your provider's current numbers.",
}


def need(cfg, key):
    v = cfg.get(key)
    if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
        sys.exit(f"'{key}' must be a non-negative number")
    return float(v)


def frac(d, key, default=None):
    v = d.get(key, default)
    if v is None:
        sys.exit(f"missing '{key}'")
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 1:
        sys.exit(f"'{key}' must be a fraction between 0 and 1")
    return float(v)


def block(cfg, name, keys):
    b = cfg.get(name)
    if b is None:
        return None
    if not isinstance(b, dict):
        sys.exit(f"'{name}' must be an object")
    for k in keys:
        if not isinstance(b.get(k), (int, float)) or isinstance(b.get(k), bool) or b[k] < 0:
            sys.exit(f"'{name}.{k}' must be a non-negative number")
    return b


def monthly(c, *, cut_in=False, cut_out=False, cache=False, route=False, batch=False, retry=False, finetune=False):
    tin, tout = c["in"], c["out"]
    if cut_in: tin *= 1 - c["in_red"]
    if cut_out: tout *= 1 - c["out_red"]
    rr = c["retry_target"] if (retry and c["retry_target"] is not None) else c["retry"]
    pin, pout = (c["ft_pin"], c["ft_pout"]) if finetune else (c["pin"], c["pout"])

    def per_request(pin_, pout_, use_cache):
        if use_cache and c["cache"]:
            ch = c["cache"]; cacheable = tin * ch["f"]; plain = tin - cacheable
            write = ch["write"] if ch["write"] is not None else pin_
            cost_in = plain * pin_ + cacheable * ch["hit"] * ch["read"] + cacheable * (1 - ch["hit"]) * write
        else:
            cost_in = tin * pin_
        return (cost_in + tout * pout_) / 1e6

    prem = per_request(pin, pout, cache)
    if route and c["route"]:
        r = c["route"]
        per = r["share"] * per_request(r["pin"], r["pout"], False) + (1 - r["share"]) * prem
    else:
        per = prem
    total = c["R"] * (1 + rr) * per
    if batch and c["batch"]:
        total *= 1 - c["batch"]["share"] * c["batch"]["disc"]
    return total + (c["ft_monthly"] if finetune else 0)


def build(cfg):
    c = {"R": need(cfg, "requests_per_month"), "in": need(cfg, "avg_input_tokens"), "out": need(cfg, "avg_output_tokens"),
         "pin": need(cfg, "price_in_per_mtok"), "pout": need(cfg, "price_out_per_mtok"),
         "retry": frac(cfg, "retry_rate", 0.0), "retry_target": None,
         "in_red": frac(cfg, "input_reduction", 0.0), "out_red": frac(cfg, "output_reduction", 0.0), "cache": None, "route": None, "batch": None}
    if cfg.get("retry_rate_target") is not None:
        c["retry_target"] = frac(cfg, "retry_rate_target")
    ch = block(cfg, "cache", ["cacheable_fraction_of_input", "hit_rate", "read_price_per_mtok"])
    if ch:
        c["cache"] = {"f": frac(ch, "cacheable_fraction_of_input"), "hit": frac(ch, "hit_rate"), "read": float(ch["read_price_per_mtok"]),
                      "write": float(ch["write_price_per_mtok"]) if isinstance(ch.get("write_price_per_mtok"), (int, float)) else None}
    rt = block(cfg, "routing", ["cheap_share", "cheap_price_in_per_mtok", "cheap_price_out_per_mtok"])
    if rt:
        c["route"] = {"share": frac(rt, "cheap_share"), "pin": float(rt["cheap_price_in_per_mtok"]), "pout": float(rt["cheap_price_out_per_mtok"])}
    bt = block(cfg, "batch", ["share", "discount"])
    if bt:
        c["batch"] = {"share": frac(bt, "share"), "disc": frac(bt, "discount")}
    ft = block(cfg, "finetune", ["one_time_cost", "price_in_per_mtok", "price_out_per_mtok"])
    c["ft"] = bool(ft)
    c["ft_pin"], c["ft_pout"] = (float(ft["price_in_per_mtok"]), float(ft["price_out_per_mtok"])) if ft else (0.0, 0.0)
    c["ft_one"] = float(ft["one_time_cost"]) if ft else 0.0
    c["ft_monthly"] = float(ft["monthly_extra"]) if ft and isinstance(ft.get("monthly_extra"), (int, float)) else 0.0
    return c


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--sample" in argv:
        print(json.dumps(SAMPLE, indent=2)); return 0
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0
    try:
        if argv[0] == "-":
            cfg = json.load(sys.stdin)
        else:
            with open(argv[0], encoding="utf-8-sig") as f:
                cfg = json.load(f)
    except (OSError, ValueError) as e:
        sys.exit(f"Cannot read config: {e}")
    if not isinstance(cfg, dict):
        sys.exit("Config must be a JSON object")
    c = build(cfg)
    base = monthly(c)
    print("# LLM cost model (monthly, USD)\n")
    print(f"- Volume: {c['R']:,.0f} requests x ({c['in']:,.0f} in + {c['out']:,.0f} out tokens), retry overhead {c['retry']:.1%}")
    per_req = base / (c["R"] * (1 + c["retry"])) if c["R"] else 0.0
    print(f"- **Baseline: ${base:,.2f}/month** (${per_req:.5f} per request)\n")
    rows = [("Trim input (input_reduction)", dict(cut_in=True), c["in_red"] > 0), ("Shorter outputs (output_reduction)", dict(cut_out=True), c["out_red"] > 0),
            ("Prompt caching", dict(cache=True), c["cache"] is not None), ("Model routing (cheap model share)", dict(route=True), c["route"] is not None),
            ("Batch / async share", dict(batch=True), c["batch"] is not None), ("Fewer retries (retry_rate_target)", dict(retry=True), c["retry_target"] is not None)]
    active, table = {}, []
    for name, kw, on in rows:
        if not on:
            continue
        v = monthly(c, **kw); active.update(kw)
        table.append(f"| {name} | ${v:,.2f} | ${base - v:,.2f} | {(base - v) / base:.1%} |" if base else f"| {name} | ${v:,.2f} | - | - |")
    if table:
        print("| Lever (applied alone) | Monthly cost | Saving | % |\n|---|---|---|---|\n" + "\n".join(table))
    else:
        print("- No optimisation levers configured (see the optional keys in --help).")
    if active and base:
        allv = monthly(c, **active)
        print(f"\n**All levers together (approximate; effects interact): ${allv:,.2f}/month, saving ${base - allv:,.2f} ({(base - allv) / base:.1%})**")
    if c["ft"]:
        fv = monthly(c, finetune=True); sav = base - fv
        print("\n## Fine-tuning break-even")
        print(f"- Cost with the fine-tuned model: ${fv:,.2f}/month (incl. monthly extra); one-time cost ${c['ft_one']:,.2f}")
        print(f"- Monthly saving vs baseline: ${sav:,.2f}" + (f" -> payback in {c['ft_one'] / sav:.1f} months" if sav > 0 else " -> never pays back at these numbers"))
    print("\n## Caveats\n- Prices and effects are YOUR inputs; verify them against your provider's current price list and your measured cache hit rate.")
    print("- Every lever can change quality. Re-run your evaluation set after each change; never ship a saving you have not quality-checked.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
