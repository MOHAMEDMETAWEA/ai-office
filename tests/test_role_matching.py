"""A plan that names a teammate the way the roster shows them must still find that teammate."""
import unittest
from tests.helpers import fresh
from office import db


class RoleMatching(unittest.TestCase):
    def setUp(self):
        fresh()

    def test_name_dash_role_finds_the_teammate(self):
        e = db.list_employees()[0]
        for probe in (f'{e["name"]} — {e["role"]}', f'{e["name"]} - {e["role"]}', f'{e["name"]} ({e["role"]})'):
            got = db.employee_by_role(probe)
            self.assertIsNotNone(got, f"a plan naming {probe!r} found nobody")
            self.assertEqual(got["id"], e["id"])

    def test_a_stranger_is_still_refused(self):
        self.assertIsNone(db.employee_by_role("Nobody At All"))


if __name__ == "__main__":
    unittest.main()
