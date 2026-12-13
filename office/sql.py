"""The one place the SQL dialect lives.

Every query in the app is written in one style: `?` placeholders and an INTEGER primary key that
increments itself. That is SQLite's style, and SQLite is the right default for one machine: no server, no
connection string, and tests that run in milliseconds.

A hosted product needs Postgres, because a container's filesystem does not survive a redeploy and two
instances cannot share one file. Rather than rewrite every query, every difference between the two lives
here, and db.py asks this module for the few things that differ: the placeholder, the auto-incrementing
primary key, the table's column list, and how to insert-or-replace a row.
"""
from . import config

def backend():
    """'postgres' when a Postgres connection string is configured, otherwise 'sqlite'."""
    url = (getattr(config, "DATABASE_URL", "") or "").strip()
    return "postgres" if url.startswith(("postgres://", "postgresql://")) else "sqlite"

def placeholder():
    return "%s" if backend() == "postgres" else "?"

def adapt(sql):
    """Rewrite the `?` placeholders the queries are written with into the backend's style.

    A `?` inside a quoted SQL string would be rewritten too; no query in this app has one, and the day one
    does, this is the function that has to grow a parser instead of a replace."""
    if backend() != "postgres":
        return sql
    return sql.replace("?", "%s")

def autoincrement_pk():
    return "BIGSERIAL PRIMARY KEY" if backend() == "postgres" else "INTEGER PRIMARY KEY AUTOINCREMENT"

def schema(text):
    """The CREATE TABLE script with the primary-key style this backend understands."""
    return text.replace("@PK@", autoincrement_pk())

def statements(text):
    """One statement at a time: SQLite's executescript and Postgres's cursor disagree about batching."""
    return [s.strip() for s in schema(text).split(";") if s.strip()]

def safe_ident(name):
    """A schema or table name the app builds itself. Anything else is a bug, not a name to escape."""
    import re
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name or ""):
        raise ValueError(f"unsafe identifier {name!r}")
    return name

def is_duplicate(exc):
    """True when a write failed because the row was already there, whichever driver said so."""
    if exc.__class__.__name__ == "IntegrityError":        # sqlite3
        return True
    return exc.__class__.__name__ in ("UniqueViolation", "IntegrityError")  # psycopg

def insertion_order():
    """The column that keeps rows in the order they were written.

    SQLite has a hidden rowid; Postgres has no rowid, and ctid is the closest thing to "the order these
    rows physically landed", which is what every ORDER BY rowid in the app actually means."""
    return "ctid" if backend() == "postgres" else "rowid"

def upsert(table, columns, keys):
    """Write a row, replacing the one with the same key, in each dialect's own words."""
    cols = ", ".join(columns)
    marks = ", ".join([placeholder()] * len(columns))
    if backend() != "postgres":
        return f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({marks})"
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in columns if c not in keys)
    return (f"INSERT INTO {table} ({cols}) VALUES ({marks}) "
            f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {sets}")


def table_columns(cursor, table):
    """The column names of a table that may predate the current schema."""
    if backend() == "postgres":
        rows = cursor.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                              (table,)).fetchall()
        return {r[0] for r in rows}
    return {r[1] for r in cursor.execute(f"PRAGMA table_info({table})").fetchall()}

def add_column(cursor, table, column, kind="TEXT"):
    """ALTER TABLE ... ADD COLUMN, which both backends spell the same way, with IF NOT EXISTS where it exists."""
    if backend() == "postgres":
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {kind}")
    elif column not in table_columns(cursor, table):
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

def insert_or_replace(table, columns):
    """A row written again with the same primary key replaces the old one, in each dialect's own words."""
    cols = ", ".join(columns)
    marks = ", ".join([placeholder()] * len(columns))
    if backend() != "postgres":
        return f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({marks})"
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in columns if c != "id")
    return f"INSERT INTO {table} ({cols}) VALUES ({marks}) ON CONFLICT (id) DO UPDATE SET {sets}"
