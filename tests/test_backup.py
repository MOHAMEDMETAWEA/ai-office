"""A copy of the rows that can outlive the database they came from.

The store that holds this office's files sits on a free Postgres with a deletion date printed on it. A backup is
not a fix for that; it is what turns a loss into a decision. These tests lock down the two answers an operator
needs: which store the rows are in (host and database name, never the connection string), and a dump that really
carries the files.
"""
import base64, unittest
from tests.helpers import fresh
from office import artefacts, config, db, server


class TheStoreCanBeNamed(unittest.TestCase):
    def setUp(self):
        fresh()

    def test_it_says_which_backend_and_never_the_password(self):
        config.DATABASE_URL = ""
        info = server.store_identity()
        self.assertEqual(info["backend"], "sqlite")
        self.assertNotIn("password", str(info).lower())
        self.assertEqual(info["host"], "")

    def test_a_postgres_url_gives_the_host_and_nothing_else(self):
        config.DATABASE_URL = "postgresql://someone:secretpw@dpg-example-a.oregon.internal:5432/medagent_db"
        try:
            info = server.store_identity()
            self.assertEqual(info["backend"], "postgres")
            self.assertEqual(info["host"], "dpg-example-a.oregon.internal")
            self.assertNotIn("secretpw", str(info))
            self.assertNotIn("someone", str(info))
        finally:
            config.DATABASE_URL = ""


class TheBackupCarriesTheFiles(unittest.TestCase):
    def setUp(self):
        fresh()
        self.gm = db.employee_by_role("General Manager")

    def test_the_rows_and_the_file_bytes_leave_together(self):
        gid = db.create_goal("اكتب نصائح في ملف Word")
        t = db.create_task(gid, "Draft", "write", self.gm["id"], self.gm["id"])
        artefacts.write(t["id"], "tips.docx", "نصيحة واحدة")
        db.update_task(t["id"], "done", "wrote it")
        dump = server.backup_dump()
        self.assertEqual(len(dump["tables"]["goals"]), 1)
        self.assertEqual(len(dump["tables"]["tasks"]), 1)
        files = dump["artefact_files"]
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["name"], "tips.docx")
        raw = base64.b64decode(files[0]["body"])
        self.assertTrue(raw.startswith(b"PK"))          # a real .docx, not a name pointing at nothing
        self.assertGreater(dump["bytes"], 0)

    def test_files_can_be_left_out_when_the_rows_are_enough(self):
        dump = server.backup_dump(include_files=False)
        self.assertNotIn("artefact_files", dump)
