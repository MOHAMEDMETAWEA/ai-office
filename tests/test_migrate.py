"""The migration has to refuse to guess, and it must be able to read a private install without a target.

These are the parts of office/migrate.py that can be checked without a Postgres server, which is what CI has:
the refusal when no target is configured, reading rows out of a SQLite file, and the exact statement it would
write. The full copy is proven against a real Postgres separately, because CI has no database to copy into.
"""
import sqlite3, tempfile, unittest
from pathlib import Path

from office import config, migrate


def _sqlite_file(rows=3):
    d = Path(tempfile.mkdtemp(prefix="migrate-test-"))
    path = d / "source.db"
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE goals(id TEXT PRIMARY KEY, text TEXT)")
        for i in range(rows):
            c.execute("INSERT INTO goals VALUES(?,?)", (f"goal_{i}", f"text {i}"))
    return path


class WithoutATarget(unittest.TestCase):
    def setUp(self):
        self.saved = config.DATABASE_URL
        config.DATABASE_URL = ""
        self.addCleanup(lambda: setattr(config, "DATABASE_URL", self.saved))

    def test_a_missing_target_stops_the_migration_instead_of_writing_somewhere(self):
        with self.assertRaises(SystemExit):
            migrate.run(apply=False)

    def test_the_command_line_also_refuses(self):
        with self.assertRaises(SystemExit):
            migrate.main([])


class ReadingTheSource(unittest.TestCase):
    def test_rows_come_out_as_dicts(self):
        path = _sqlite_file(3)
        rows = migrate._sqlite_rows(str(path), "goals")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["id"], "goal_0")
        self.assertEqual(rows[2]["text"], "text 2")

    def test_a_table_that_is_not_there_is_no_rows_rather_than_an_error(self):
        path = _sqlite_file(1)
        self.assertEqual(migrate._sqlite_rows(str(path), "notes"), [])

    def test_an_unsafe_table_name_is_refused(self):
        path = _sqlite_file(1)
        with self.assertRaises(ValueError):
            migrate._sqlite_rows(str(path), "goals; DROP TABLE goals")


class TheStatementItWrites(unittest.TestCase):
    def test_a_row_that_already_exists_is_left_alone(self):
        """Re-running a migration must not fail on a key the target already has, and must not overwrite it."""
        written = []
        migrate._copy_rows([{"id": "g1", "text": "hello"}], "goals", lambda q, a: written.append((q, a)))
        self.assertEqual(len(written), 1)
        query, args = written[0]
        self.assertIn("INSERT INTO goals", query)
        self.assertIn("ON CONFLICT DO NOTHING", query)
        self.assertEqual(args, ("g1", "hello"))

    def test_the_placeholder_is_the_backend_spelling(self):
        """SQLite wants ?, Postgres wants %s: the statement comes from the dialect, not from a literal here."""
        written = []
        migrate._copy_rows([{"id": "g1"}], "goals", lambda q, a: written.append(q))
        expected = "?" if migrate.sql.backend() == "sqlite" else "%s"
        self.assertIn(f"VALUES ({expected})", written[0])


if __name__ == "__main__":
    unittest.main()
