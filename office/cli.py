"""Usage: python -m office.cli "Launch a campaign for a new coffee brand" [--mock]"""
import json, sys
from . import config, db, events, orchestrator, seed
from .llm import get_llm

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--mock" in sys.argv: config.LLM_PROVIDER = "mock"
    if not args: sys.exit(__doc__)
    seed.seed()
    events.subscribe(lambda e: print(f"· {e['type']:<17}", {k: v for k, v in e.items() if k in ("name", "state", "status", "owner", "run_status")}))
    g = orchestrator.run_goal(args[0], get_llm())
    print("\n=== Tasks ==="); [print(f"[{t['status']}] {t['title']}\n{t['output']}\n") for t in db.list_tasks(g["id"])]
    print("=== CEO report ===\n" + (g["report"] or ""))
    print("\nusage:", json.dumps(db.usage_summary(g["id"])), "| goal status:", g["status"])

if __name__ == "__main__": main()
