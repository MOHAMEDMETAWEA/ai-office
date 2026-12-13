"""Identity and the tenant boundary: the two things that decide whether a company can use this."""
import os, tempfile, unittest
from office import accounts, config, tenancy


class Identity(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.acc = accounts.Accounts(os.path.join(self.dir, "users.db"))

    def test_a_password_is_never_stored_and_never_matches_by_luck(self):
        user, code = self.acc.create_user("Sam@Example.com ", "correct horse battery")
        self.assertEqual(user["email"], "sam@example.com")                 # normalised
        self.assertTrue(code)
        self.assertIsNotNone(self.acc.authenticate("sam@example.com", "correct horse battery"))
        self.assertIsNone(self.acc.authenticate("sam@example.com", "wrong password here"))
        self.assertIsNone(self.acc.authenticate("nobody@example.com", "correct horse battery"))

    def test_the_same_password_hashes_differently_for_two_people(self):
        a, _ = self.acc.create_user("a@example.com", "same password 123")
        b, _ = self.acc.create_user("b@example.com", "same password 123")
        import sqlite3
        rows = {r[0]: r[1] for r in sqlite3.connect(self.acc.path).execute("SELECT email,pw FROM users")}
        self.assertNotEqual(rows["a@example.com"], rows["b@example.com"])  # per-user salt
        self.assertNotIn("same password 123", "".join(rows.values()))

    def test_weak_passwords_and_bad_emails_are_refused(self):
        with self.assertRaises(ValueError): self.acc.create_user("x@example.com", "short")
        with self.assertRaises(ValueError): self.acc.create_user("not-an-email", "long enough password")
        self.acc.create_user("x@example.com", "long enough password")
        with self.assertRaises(ValueError): self.acc.create_user("x@example.com", "another long password")
        with self.assertRaises(ValueError): self.acc.create_user("X@Example.com", "another long password")

    def test_a_session_resolves_and_can_be_revoked(self):
        user, _ = self.acc.create_user("c@example.com", "long enough password")
        token = self.acc.new_session(user["id"])
        self.assertEqual(self.acc.session_user(token)["id"], user["id"])
        self.acc.revoke(token)
        self.assertIsNone(self.acc.session_user(token))
        self.assertIsNone(self.acc.session_user("made-up-token"))
        self.assertIsNone(self.acc.session_user(None))

    def test_a_recovery_code_works_once_and_kills_old_sessions(self):
        user, code = self.acc.create_user("d@example.com", "long enough password")
        token = self.acc.new_session(user["id"])
        fresh = self.acc.use_recovery_code("d@example.com", code, "a brand new password")
        self.assertIsNotNone(self.acc.authenticate("d@example.com", "a brand new password"))
        self.assertIsNone(self.acc.session_user(token))                     # old sessions revoked
        with self.assertRaises(ValueError):                                  # the old code is burned
            self.acc.use_recovery_code("d@example.com", code, "another new password")
        self.assertIsNotNone(self.acc.authenticate("d@example.com", "a brand new password"))
        self.assertTrue(fresh)


class TenantBoundary(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = tenancy.SQLiteTenants(self.dir)
        self.previous = (config.DB_PATH, config.DATA_DIR, config.SKILLS_DIR)
        config.DATA_DIR = os.path.join(self.dir, "data"); config.SKILLS_DIR = os.path.join(self.dir, "skills")

    def tearDown(self):
        config.DB_PATH, config.DATA_DIR, config.SKILLS_DIR = self.previous

    def test_each_company_gets_its_own_file_and_deleting_it_deletes_it(self):
        a, b = self.store.create("t_acme"), self.store.create("t_other")
        self.assertNotEqual(a, b)
        self.assertTrue(self.store.exists("t_acme"))
        self.store.delete("t_acme")
        self.assertFalse(self.store.exists("t_acme"))
        self.assertTrue(self.store.exists("t_other"))

    def test_a_tenant_id_cannot_walk_out_of_the_directory(self):
        for bad in ("../escape", "a/b", "", None, "a b"):
            with self.assertRaises(ValueError): self.store.path(bad)

    def test_the_backend_is_a_configuration_choice(self):
        """SQLite unless something says otherwise, and an unknown name is refused rather than silently ignored."""
        self.assertEqual(tenancy.store().backend, "sqlite")
        previous = config.TENANT_BACKEND
        try:
            config.TENANT_BACKEND = "postgres"
            self.assertEqual(tenancy.store().backend, "postgres")     # chosen, not connected
            config.TENANT_BACKEND = "not-a-backend"
            with self.assertRaises(ValueError): tenancy.store()
        finally:
            config.TENANT_BACKEND = previous

    def test_auto_follows_the_database(self):
        """One setting is enough: a Postgres deployment gets schemas, and a private install keeps its files."""
        previous_backend, previous_url = config.TENANT_BACKEND, config.DATABASE_URL
        try:
            config.TENANT_BACKEND = "auto"
            config.DATABASE_URL = ""
            self.assertEqual(tenancy.store().backend, "sqlite")
            config.DATABASE_URL = "postgresql://user@example.invalid/db"
            self.assertEqual(tenancy.store().backend, "postgres")
            self.assertEqual(tenancy.pg_schema("co_acme"), "tenant_co_acme")
            config.DATABASE_URL = ""
            self.assertIsNone(tenancy.pg_schema("co_acme"))
        finally:
            config.TENANT_BACKEND, config.DATABASE_URL = previous_backend, previous_url


if __name__ == "__main__": unittest.main()
