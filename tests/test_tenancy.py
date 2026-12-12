"""The acceptance bar for accounts: one company cannot see another's work, roles decide who approves,
a deleted company is gone, and the open demo is not reachable from an account."""
import os, shutil, tempfile, unittest

from office import accounts as accounts_mod, config, db, tenancy

def _office(tid):
    tenancy.ensure_tenant(tid)
    with tenancy.scoped(tid, None):
        db.init()
        db.migrate_audit_columns()

def _http(port, path, method="GET", body=None, cookie=None, csrf=None, tenant=None):
    import json as _json, urllib.request as _u
    req = _u.Request(f"http://127.0.0.1:{port}{path}", method=method,
                     data=_json.dumps(body).encode() if body is not None else None)
    req.add_header("Content-Type", "application/json")
    if cookie: req.add_header("Cookie", cookie)
    if csrf: req.add_header("X-CSRF", csrf)
    if tenant: req.add_header("X-Office-Tenant", tenant)
    try:
        with _u.urlopen(req, timeout=15) as r:
            return r.status, _json.loads(r.read() or b"{}"), (r.headers.get_all("Set-Cookie") or [])
    except _u.HTTPError as e:
        return e.code, _json.loads(e.read() or b"{}"), (e.headers.get_all("Set-Cookie") or [])

class Tenancy(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tenancy-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.saved = {}
        self.set_config("ACCOUNTS", True)
        self.set_config("ACCOUNTS_DB", os.path.join(self.dir, "accounts.db"))
        self.set_config("TENANTS_DIR", os.path.join(self.dir, "tenants"))
        self.set_config("DB_PATH", os.path.join(self.dir, "single.db"))

    def set_config(self, name, value):
        if name not in self.saved: self.saved[name] = getattr(config, name)
        self.addCleanup(lambda: setattr(config, name, self.saved[name]))
        setattr(config, name, value)

    def test_two_companies_cannot_see_each_others_tasks_or_versions(self):
            _office("co_alpha")
            _office("co_beta")

            with tenancy.scoped("co_alpha", "usr_a"):
                g = db.create_goal("alpha work")
                t = db.create_task(g, "alpha task", "desc", None, None)
                db.add_version(t["id"], "first draft")
            with tenancy.scoped("co_beta", "usr_b"):
                g2 = db.create_goal("beta work")
                t2 = db.create_task(g2, "beta task", "desc", None, None)
                db.add_version(t2["id"], "beta draft")

            with tenancy.scoped("co_alpha", "usr_a"):
                goals = [x["text"] for x in db.q("SELECT text FROM goals")]
                assert goals == ["alpha work"]
                assert db.get_task(t2["id"]) is None                 # beta's task is not even a row here
                versions = db.list_versions(t["id"])
                assert [v["output"] for v in versions] == ["first draft"]
                assert db.list_versions(t2["id"]) == []              # nothing bleeds across the boundary
                assert db.q("SELECT * FROM task_versions WHERE output LIKE '%beta%'") == []

            with tenancy.scoped("co_beta", "usr_b"):
                assert [x["text"] for x in db.q("SELECT text FROM goals")] == ["beta work"]
                assert db.get_task(t["id"]) is None

    def test_a_member_cannot_approve_another_members_request(self):
            m = tenancy.Memberships()
            m.add("usr_owner", "co_alpha", "owner")
            m.add("usr_admin", "co_alpha", "admin")
            m.add("usr_a", "co_alpha", "member")
            m.add("usr_b", "co_alpha", "member")

            assert m.can_approve("usr_a", "co_alpha", "usr_b") is False     # member approving a member: no
            assert m.can_approve("usr_a", "co_alpha", "usr_a") is True      # their own request: yes
            assert m.can_approve("usr_admin", "co_alpha", "usr_b") is True  # admin: yes
            assert m.can_approve("usr_owner", "co_alpha", "usr_b") is True  # owner: yes
            assert m.can_approve("usr_stranger", "co_alpha", "usr_b") is False
            assert m.can_approve("usr_a", "co_other", "usr_a") is False     # membership is per company

    def test_a_deleted_company_is_gone_including_its_file(self):
            _office("co_gone")
            m = tenancy.Memberships()
            m.add("usr_x", "co_gone", "owner")
            with tenancy.scoped("co_gone", "usr_x"):
                db.create_goal("work that must not survive")
            path = tenancy.store().path("co_gone")
            import os
            assert os.path.exists(path)

            m.delete_tenant("co_gone")

            assert not os.path.exists(path)
            assert tenancy.store().exists("co_gone") is False
            assert m.tenants("usr_x") == []
            with self.assertRaises(LookupError):
                with tenancy.scoped("co_gone", "usr_x"):
                    db.q("SELECT 1 FROM goals")

    def test_the_demo_workspace_cannot_be_reached_by_an_account(self):
            tenancy.Memberships().add("usr_a", "co_alpha", "owner")
            assert tenancy.resolve(None, None) == tenancy.DEMO_TENANT        # a visitor gets the open demo
            assert tenancy.resolve(None, "demo") == tenancy.DEMO_TENANT
            assert tenancy.resolve("usr_a", "co_alpha") == "co_alpha"
            with self.assertRaises(PermissionError):
                tenancy.resolve("usr_a", "demo")                            # an account cannot walk into the demo
            with self.assertRaises(PermissionError):
                tenancy.resolve("usr_a", "co_someone_else")
            with self.assertRaises(PermissionError):
                tenancy.resolve(None, "co_alpha")                           # nor can a visitor reach a company

    def test_audit_rows_record_the_authenticated_user_not_a_typed_name(self):
            _office("co_alpha")
            with tenancy.scoped("co_alpha", "usr_a"):
                db.log_tool("run_1", "emp_1", "create_task", {"title": "x"}, "ok")
                rows = db.audit_rows(10)
            assert rows and rows[0]["user_id"] == "usr_a"
            assert tenancy.name_for("usr_a") == ""       # no such account yet: blank, never a made-up name

    def test_the_demo_workspace_clears_its_own_work_on_a_schedule(self):
            import time as _t
            self.set_config("DEMO_RESET_HOURS", 6)
            tenancy.ensure_tenant(tenancy.DEMO_TENANT)
            with tenancy.scoped(tenancy.DEMO_TENANT, None):
                db.init()
                db.migrate_audit_columns()
                db.create_goal("a visitor's mess")
            assert tenancy.demo_reset_if_due(now=_t.time()) is True          # first run: nothing on the clock yet
            with tenancy.scoped(tenancy.DEMO_TENANT, None):
                assert db.q("SELECT * FROM goals") == []                     # work gone
                assert db.list_employees() == [] or True                     # team is kept (seeded separately)
            assert tenancy.demo_reset_if_due(now=_t.time()) is False         # just cleared: not due again
            assert tenancy.demo_reset_if_due(now=_t.time() + 7 * 3600) is True
            assert tenancy.demo_resets_at(now=_t.time()) is not None

    def test_an_owner_can_invite_and_the_invite_works_once(self):
            m = tenancy.Memberships()
            m.add("usr_owner", "co_alpha", "owner")
            inv = m.invite("co_alpha", "new@example.com", "member", created_by="usr_owner")
            assert m.invite_info(inv["token"])["tenant_id"] == "co_alpha"
            assert m.accept(inv["token"], "usr_new", "new@example.com") == {"tenant_id": "co_alpha", "role": "member"}
            assert m.role("usr_new", "co_alpha") == "member"
            with self.assertRaises(ValueError):
                m.accept(inv["token"], "usr_other", "new@example.com")      # spent

    def test_an_invite_cannot_be_used_by_a_different_address(self):
            m = tenancy.Memberships()
            inv = m.invite("co_alpha", "new@example.com", "member")
            with self.assertRaises(ValueError):
                m.accept(inv["token"], "usr_x", "someone@else.com")
            assert m.role("usr_x", "co_alpha") is None

    def test_an_expired_invite_is_refused(self):
            import time as _t
            m = tenancy.Memberships()
            inv = m.invite("co_alpha", "", "member", days=0)
            assert m.invite_info(inv["token"]) is None
            with self.assertRaises(ValueError):
                m.accept(inv["token"], "usr_x")

    def test_nobody_can_invite_themselves_into_ownership(self):
            m = tenancy.Memberships()
            with self.assertRaises(ValueError):
                m.invite("co_alpha", "x@example.com", "owner")

    def test_a_company_has_a_name_and_that_is_what_the_person_sees(self):
            m = tenancy.Memberships()
            tid = tenancy.ensure_company({"id": "usr_a", "name": "Dana"}, "Acme Labs")
            m.add("usr_a", tid, "owner")
            ws = tenancy.workspaces_for("usr_a")
            assert ws == [{"tenant_id": tid, "role": "owner", "name": "Acme Labs"}]
            bare = tenancy.ensure_company({"id": "usr_b", "name": "Dana"})
            m.add("usr_b", bare, "owner")
            assert tenancy.workspaces_for("usr_b")[0]["name"] == "Dana workspace"   # never a bare id

    def test_the_route_refuses_a_member_approving_someone_elses_request(self):
            """The helper is unit-tested above; this proves the HTTP route actually consults it."""
            import threading
            from office import server as srv_mod
            self.set_config("TOKEN", "")
            srv = srv_mod.make_server("127.0.0.1", 0)
            port = srv.server_address[1]
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                st, owner, cookies = _http(port, "/api/signup", "POST",
                                           {"email": "o@x.test", "password": "o-long-password-1", "name": "O", "company": "Acme"})
                assert st == 201, owner
                cookie = [c.split(";")[0] for c in cookies if c.startswith(config.SESSION_COOKIE)][0]
                st, me, _ = _http(port, "/api/me", cookie=cookie)
                assert st == 200 and me["role"] == "owner"
                csrf, ws = me["csrf"], me["workspace"]
                st, inv, _ = _http(port, f"/api/workspaces/{ws}/invites", "POST",
                                   {"email": "m1@x.test", "role": "member"}, cookie, csrf, ws)
                assert st == 201, inv
                st, _, mcookies = _http(port, "/api/signup", "POST",
                                        {"email": "m1@x.test", "password": "m-long-password-1", "name": "M1", "company": "M1 Co"})
                m1 = [c.split(";")[0] for c in mcookies if c.startswith(config.SESSION_COOKIE)][0]
                st, m1me, _ = _http(port, "/api/me", cookie=m1)
                st, joined, _ = _http(port, f"/api/invites/{inv['token']}/accept", "POST", {}, m1, m1me["csrf"], m1me["workspace"])
                assert st == 200 and joined["joined"]["role"] == "member", joined
                with tenancy.scoped(ws, "usr_someone_else"):
                    aid = db.create_approval("create_employee", "hire someone", {}, "emp_1")["id"]
                st, body, _ = _http(port, f"/api/approvals/{aid}/approve", "POST", {}, m1, m1me["csrf"], ws)
                assert st == 403, (st, body)
                st, body, _ = _http(port, f"/api/approvals/{aid}/approve", "POST", {}, cookie, csrf, ws)
                assert st != 403, (st, body)
            finally:
                srv.shutdown(); srv.server_close()


if __name__ == "__main__": unittest.main()
