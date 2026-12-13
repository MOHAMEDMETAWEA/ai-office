import unittest
from office import approvals, catalog, company, db
from tests.helpers import fresh

class Company(unittest.TestCase):
    def setUp(self): fresh()

    def test_empty_then_save(self):
        c = company.get(); self.assertEqual((c["name"], c["type"], c["recommended"]), ("", "", []))
        c = company.save("  Nile Shop ", "ecommerce")
        self.assertEqual(c["name"], "Nile Shop"); self.assertEqual(len(c["recommended"]), 5)
        self.assertEqual(company.get()["name"], "Nile Shop")          # persisted

    def test_validation(self):
        for n, t in (("", "ecommerce"), ("x", "ecommerce"), ("A" * 61, "ecommerce"), ("Okay", "nope")):
            with self.assertRaises(ValueError): company.save(n, t)
        with self.assertRaises(ValueError): company.request_team()    # nothing saved yet

    def test_every_type_points_at_real_roles(self):
        keys = {c[0] for c in catalog.CATALOG}
        for t, (label, rec) in company.TYPES.items():
            self.assertTrue(rec and set(rec) <= keys, t)

    def test_starter_team_needs_approval_and_skips_existing(self):
        company.save("Nile Shop", "ecommerce"); n0 = len(db.list_employees())
        made = company.request_team()
        self.assertEqual((len(made), len(db.list_employees())), (5, n0))     # requests only
        self.assertEqual(company.request_team(), [])                          # no duplicates
        approvals.approve(made[0]["id"]); self.assertEqual(len(db.list_employees()), n0 + 1)
        approvals.reject(made[1]["id"])
        self.assertEqual(len(company.request_team()), 1)                      # only the rejected one again

    def test_name_clash_skips_only_that_role(self):
        db.create_employee("Dalia", "Support Lead", "Handles customers for the whole company.", ["load_skill"], [])
        company.save("Nile Shop", "ecommerce")
        made = company.request_team()
        self.assertEqual(len(made), 4)
        self.assertNotIn("Customer Service", [a["payload"]["role"] for a in made])

    def test_owner_has_no_hardcoded_default_and_is_editable(self):
        # The office used to be named after one person by default, so every new account's office carried that
        # name until they noticed. Nothing is defaulted now: the account supplies it, or the person types it.
        self.assertEqual(company.get()["owner"], "")
        self.assertEqual(company.save("Nile Shop", "ecommerce")["owner"], "")
        self.assertEqual(company.save("Nile Shop", "ecommerce", "Mostafa")["owner"], "Mostafa")
        with self.assertRaises(ValueError): company.save("Nile Shop", "ecommerce", "x")
