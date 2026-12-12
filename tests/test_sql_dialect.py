"""Every difference between SQLite and Postgres lives in office/sql.py. These tests hold that seam: the
default is SQLite, a Postgres URL changes the dialect and nothing else, and no query is written twice."""
import unittest

from office import config, sql


class TheDialectLivesInOnePlace(unittest.TestCase):
    def setUp(self):
        self._url = config.DATABASE_URL
        self.addCleanup(setattr, config, "DATABASE_URL", self._url)

    def test_sqlite_is_the_default(self):
        config.DATABASE_URL = ""
        self.assertEqual(sql.backend(), "sqlite")
        self.assertEqual(sql.placeholder(), "?")
        self.assertEqual(sql.adapt("SELECT 1 WHERE a=?"), "SELECT 1 WHERE a=?")
        self.assertEqual(sql.autoincrement_pk(), "INTEGER PRIMARY KEY AUTOINCREMENT")
        self.assertEqual(sql.insert_or_replace("runs", ["id", "status"]),
                         "INSERT OR REPLACE INTO runs (id, status) VALUES (?, ?)")

    def test_a_postgres_url_changes_the_dialect_and_nothing_else(self):
        config.DATABASE_URL = "postgresql://user:pass@host/db"
        self.assertEqual(sql.backend(), "postgres")
        self.assertEqual(sql.placeholder(), "%s")
        self.assertEqual(sql.adapt("SELECT 1 WHERE a=?"), "SELECT 1 WHERE a=%s")
        self.assertEqual(sql.autoincrement_pk(), "BIGSERIAL PRIMARY KEY")
        up = sql.insert_or_replace("runs", ["id", "status"])
        self.assertIn("INSERT INTO runs", up)
        self.assertIn("ON CONFLICT (id) DO UPDATE SET", up)
        self.assertIn("status = EXCLUDED.status", up)
        self.assertIn("%s", up)
        self.assertNotIn("id = EXCLUDED.id", up, "the key is the conflict target, not something to rewrite")

    def test_the_schema_script_follows_the_backend(self):
        config.DATABASE_URL = ""
        self.assertIn("INTEGER PRIMARY KEY AUTOINCREMENT", sql.schema("CREATE TABLE t(id @PK@)"))
        config.DATABASE_URL = "postgres://x/y"
        self.assertIn("BIGSERIAL PRIMARY KEY", sql.schema("CREATE TABLE t(id @PK@)"))

    def test_the_schema_runs_one_statement_at_a_time(self):
        stmts = sql.statements("CREATE TABLE a(id TEXT); CREATE TABLE b(id TEXT);")
        self.assertEqual(len(stmts), 2)
        self.assertTrue(stmts[0].startswith("CREATE TABLE a"))
        self.assertTrue(stmts[1].startswith("CREATE TABLE b"))

    def test_a_table_that_predates_the_schema_gains_its_columns(self):
        from office import db
        db.init()
        with db.conn() as c:
            cols = sql.table_columns(c, "audit_log")
            self.assertIn("user_id", cols)
            sql.add_column(c, "audit_log", "user_id")        # already there: must not raise
            sql.add_column(c, "audit_log", "brand_new", "TEXT")
            self.assertIn("brand_new", sql.table_columns(c, "audit_log"))


if __name__ == "__main__": unittest.main()


class TheAddressIsResolvedToIPv4(unittest.TestCase):
    """A host with no IPv6 route must not read as a bad password: the address is resolved here, and the
    hostname still does TLS."""

    def test_a_hostname_is_resolved_to_an_address(self):
        from office import db
        kw = db._pg_addr("postgresql://u:p@example.invalid:5432/db")
        self.assertEqual(kw, {}, "an unresolvable host should hand libpq nothing rather than a wrong address")

    def test_a_resolvable_host_gets_an_ipv4_address(self):
        from office import db
        kw = db._pg_addr("postgresql://u:p@localhost:5432/db")
        self.assertIn("hostaddr", kw)
        self.assertRegex(kw["hostaddr"], r"^\d+\.\d+\.\d+\.\d+$")
