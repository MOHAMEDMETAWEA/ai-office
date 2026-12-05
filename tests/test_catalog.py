import unittest
from office import approvals, catalog, db, skills
from tests.helpers import fresh

class Catalog(unittest.TestCase):
    def setUp(self): fresh()

    def test_every_entry_is_valid(self):
        have = skills.list_skills(); names = [c[1] for c in catalog.CATALOG]
        self.assertEqual(len(catalog.CATALOG), 10); self.assertEqual(len(set(names)), 10)
        for k, n, r, jd, t, s in catalog.CATALOG:
            from office.tools import validate_new_employee
            validate_new_employee({"name": n, "role": r, "job_description": jd, "tools": t, "skills": s})
            self.assertTrue(set(s) <= set(have), k)

    def test_hire_needs_approval_then_creates(self):
        n0 = len(db.list_employees())
        a = catalog.request_hire("sales-rep")
        self.assertEqual(len(db.list_employees()), n0)           # nothing before approval
        self.assertTrue(next(c for c in catalog.listing() if c["key"] == "sales-rep")["pending"])
        with self.assertRaises(ValueError): catalog.request_hire("sales-rep")   # no duplicate request
        approvals.approve(a["id"])
        self.assertEqual(len(db.list_employees()), n0 + 1)
        row = next(c for c in catalog.listing() if c["key"] == "sales-rep")
        self.assertTrue(row["hired"]); self.assertFalse(row["pending"])
        with self.assertRaises(ValueError): catalog.request_hire("sales-rep")

    def test_reject_and_unknown(self):
        a = catalog.request_hire("legal"); approvals.reject(a["id"])
        self.assertFalse(next(c for c in catalog.listing() if c["key"] == "legal")["hired"])
        with self.assertRaises(LookupError): catalog.request_hire("nope")

    def test_all_ten_can_be_hired(self):
        for c in catalog.CATALOG: approvals.approve(catalog.request_hire(c[0])["id"])
        self.assertEqual(len(db.list_employees()), 19)
