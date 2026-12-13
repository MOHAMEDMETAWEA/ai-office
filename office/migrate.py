"""Move a private install's data into Postgres, dry-run first, and never delete the original.

A SQLite install keeps its people in one file and each company in its own file. A hosted deployment keeps the same
rows in Postgres: the application tables in the public schema, and one schema per company. This module is the one
place that moves data from the first shape to the second.

It is dry by default. `python -m office.migrate` prints exactly what it would copy, table by table, and writes
nothing. `--apply` performs the copy, compares row counts, and renames each SQLite file to `.migrated` so the
original bytes are still on disk. Nothing is ever deleted, and a table that already holds rows in the target is
reported and skipped rather than merged.

Exit codes: 0 nothing to do or everything copied and verified, 3 a target is missing or rows already exist,
4 the copy ran but a table did not match afterwards.
"""
import argparse, json, os, sqlite3, sys
from pathlib import Path

from . import config, db, sql, tenancy

# The application's own tables: people, sessions, memberships, invites. They live in the target's public schema.
APP_TABLES = ["users", "sessions", "memberships", "invites"]
# The office tables, in the order a company's data was created. The numeric id is copied as it is and the
# sequence is moved past it, because other rows point at those ids for ordering.
OFFICE_TABLES = ["employees", "goals", "tasks", "runs", "audit_log", "approvals", "messages", "notes",
                 "schedules", "meetings", "task_versions", "evals", "meta"]
SERIAL_TABLES = {"audit_log", "messages", "notes", "task_versions", "evals"}


def _target_ready():
    if sql.backend() != "postgres":
        raise SystemExit(json.dumps({"ok": False, "error": "no Postgres target: set DATABASE_URL first"}))


def _sqlite_tables(path):
    with sqlite3.connect(path) as c:
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _sqlite_rows(path, table):
    """Every row of one SQLite table as dicts. Missing table means no rows, not an error."""
    with sqlite3.connect(path) as c:
        c.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in c.execute(f"SELECT * FROM {sql.safe_ident(table)}")]
        except sqlite3.OperationalError:
            return []


def _pg_count(schema, table):
    """How many rows the target holds in one table, or None when the table is not there yet."""
    if schema:
        with db._postgres(schema) as c:
            exists = c.execute("SELECT to_regclass(%s) AS t", (f"{schema}.{table}",)).fetchone()
            if not exists or not exists["t"]: return None
            return c.execute(f"SELECT count(*) AS n FROM {sql.safe_ident(table)}").fetchone()["n"]
    with db.app_conn() as c:
        exists = c.execute("SELECT to_regclass(%s) AS t", (f"public.{table}",)).fetchone()
        if not exists or not exists["t"]: return None
        return c.execute(f"SELECT count(*) AS n FROM {sql.safe_ident(table)}").fetchone()["n"]


def plan():
    """What a migration would move, without touching the target. This is what the dry run prints."""
    _target_ready()
    out = {"target": "postgres", "accounts": None, "companies": [], "nothing_to_do": True}
    accounts_path = Path(config.ACCOUNTS_DB)
    if accounts_path.exists():
        counts = {t: len(_sqlite_rows(accounts_path, t)) for t in APP_TABLES if t in _sqlite_tables(accounts_path)}
        out["accounts"] = {"source": str(accounts_path), "tables": counts,
                           "rows": sum(counts.values())}
        out["nothing_to_do"] = out["nothing_to_do"] and sum(counts.values()) == 0
    store = tenancy.SQLiteTenants(config.TENANTS_DIR)
    for tenant_id in store.list():
        path = store.path(tenant_id)
        counts = {t: len(_sqlite_rows(path, t)) for t in OFFICE_TABLES if t in _sqlite_tables(path)}
        out["companies"].append({"tenant_id": tenant_id, "source": path, "tables": counts,
                                 "rows": sum(counts.values()),
                                 "already_in_target": _pg_count(tenancy.PostgresTenants().schema(tenant_id), "goals")})
        out["nothing_to_do"] = out["nothing_to_do"] and sum(counts.values()) == 0
    return out


def _ensure_app_tables():
    """Create the application's tables in the target if this is a fresh database. Accounts and Memberships own
    their own schemas, so asking them to open is the honest way to make sure the tables are there."""
    from .accounts import Accounts
    from .tenancy import Memberships
    Accounts(config.ACCOUNTS_DB)
    Memberships()._invites()


def _copy_rows(rows, table, write):
    """Insert every row through the caller's write() so both the app and a company schema use the same path."""
    for row in rows:
        cols = list(row)
        marks = ", ".join([sql.placeholder()] * len(cols))
        # A row that is already there is left as it is: a company's schema may already carry the seed's meta keys,
        # and re-running a migration must not fail or overwrite what the target decided for itself.
        write(f"INSERT INTO {sql.safe_ident(table)} ({', '.join(sql.safe_ident(c) for c in cols)}) "
              f"VALUES ({marks}) ON CONFLICT DO NOTHING", tuple(row[c] for c in cols))


def run(apply=False):
    """Plan, and when `apply` is set, copy and verify. Returns the report the CLI prints."""
    report = plan()
    report["applied"] = False
    if not apply or report["nothing_to_do"]:
        return report

    conflicts = []
    # 1. the application's tables
    app_conflicts = 0
    if report["accounts"] and report["accounts"]["rows"]:
        _ensure_app_tables()
        path = report["accounts"]["source"]
        for table in APP_TABLES:
            rows = _sqlite_rows(path, table)
            if not rows: continue
            existing = _pg_count(None, table)
            if existing:
                conflicts.append({"table": table, "reason": f"target already has {existing} rows"})
                app_conflicts += 1
                continue
            with db.app_conn() as c:
                _copy_rows(rows, table, c.execute)
        report["accounts"]["copied"] = {t: _pg_count(None, t) for t in APP_TABLES}
        report["accounts"]["matches"] = all(
            (report["accounts"]["copied"].get(t) or 0) >= (report["accounts"]["tables"].get(t) or 0)
            for t in APP_TABLES)

    # 2. one schema per company
    pg = tenancy.PostgresTenants()
    for company in report["companies"]:
        schema = pg.schema(company["tenant_id"])
        if pg.exists(company["tenant_id"]):
            # A schema that is already there has rows in it: this company was migrated before, or something else
            # created it. Copying into it would either duplicate keys or merge two histories, so leave it alone.
            conflicts.append({"tenant": company["tenant_id"],
                              "reason": "the target already has a schema for this company"})
            company["copied"], company["matches"] = {}, False
            continue
        pg.create(company["tenant_id"])       # the schema and the office tables it must hold
        with tenancy.scoped(company["tenant_id"], None):
            db.x("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")   # created on first use, not by init
        company["copied"] = {}
        for table in OFFICE_TABLES:
            rows = _sqlite_rows(company["source"], table)
            if not rows:
                company["copied"][table] = _pg_count(schema, table) or 0
                continue
            existing = _pg_count(schema, table)
            if existing:
                conflicts.append({"tenant": company["tenant_id"], "table": table,
                                  "reason": f"target already has {existing} rows"})
                company["copied"][table] = existing
                continue
            with db._postgres(schema) as c:
                _copy_rows(rows, table, c.execute)
                if table in SERIAL_TABLES:
                    c.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                              f"COALESCE((SELECT max(id) FROM {sql.safe_ident(table)}), 1))")
            company["copied"][table] = _pg_count(schema, table) or 0
        # Every row of the source must be in the target. The target may hold more (a seed wrote meta keys before
        # the copy), which is not a failure; the numbers are reported either way.
        company["matches"] = all((company["copied"].get(t) or 0) >= (company["tables"].get(t) or 0)
                                 for t in OFFICE_TABLES)

    report["applied"] = True
    report["conflicts"] = conflicts
    report["matches"] = not conflicts and (report["accounts"] is None or report["accounts"].get("matches", True)) \
                        and all(c.get("matches") for c in report["companies"])

    # 3. keep the originals, marked as copied. Never delete.
    if report["accounts"] and report["accounts"]["rows"] and report["accounts"].get("matches") and not app_conflicts:
        src = Path(report["accounts"]["source"])
        src.replace(src.with_suffix(src.suffix + ".migrated"))
        report["accounts"]["renamed_to"] = str(src.with_suffix(src.suffix + ".migrated"))
    for company in report["companies"]:
        if company.get("matches") and not any(c.get("tenant") == company["tenant_id"] for c in conflicts):
            src = Path(company["source"])
            src.replace(src.with_suffix(src.suffix + ".migrated"))
            company["renamed_to"] = str(src.with_suffix(src.suffix + ".migrated"))
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description="Copy a SQLite install into Postgres. Dry unless --apply.")
    ap.add_argument("--apply", action="store_true", help="actually copy; without it nothing is written")
    args = ap.parse_args(argv)
    report = run(apply=args.apply)
    print(json.dumps(report, indent=1, default=str))
    if report.get("conflicts"): return 3
    if report.get("applied") and not report.get("matches"): return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
