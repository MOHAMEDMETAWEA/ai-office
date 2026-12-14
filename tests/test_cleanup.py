"""A stranger may use the public demo; a stranger may not wipe it."""
import http.client, json, threading, unittest

from office import config, db, server
from tests.helpers import fresh


class Base(unittest.TestCase):
    admin = ""

    def setUp(self):
        fresh(); config.ADMIN_TOKEN = self.admin
        self.srv = server.make_server("127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.gid = db.create_goal("a goal someone else made")

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); config.ADMIN_TOKEN = ""

    def call(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.request(method, path, json.dumps(body) if body is not None else None,
                  {"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse(); raw = r.read(); c.close()
        try: payload = json.loads(raw or b"{}")
        except ValueError: payload = {}
        return r.status, payload


class NoToken(Base):
    def test_a_visitor_can_read_and_create_but_not_delete(self):
        self.assertEqual(self.call("GET", "/api/state")[0], 200)
        self.assertEqual(self.call("POST", "/api/goals", {"text": "make a plan"})[0], 202)
        self.assertEqual(self.call("DELETE", f"/api/goals/{self.gid}")[0], 403)
        self.assertEqual(self.call("POST", "/api/reset")[0], 403)
        self.assertIsNotNone(db.get_goal(self.gid))          # still there

    def test_the_page_is_told_it_cannot_clean_up(self):
        self.assertFalse(self.call("GET", "/api/state")[1]["can_delete"])


class WithToken(Base):
    admin = "a-long-admin-token"

    def test_the_operator_can_delete_a_goal(self):
        """The operator path is the header, never the page: a visitor is not shown a control the server refuses."""
        self.assertFalse(self.call("GET", "/api/state")[1]["can_delete"])   # a token on the server is not a button for a visitor
        self.assertEqual(self.call("DELETE", f"/api/goals/{self.gid}")[0], 403)          # no header
        self.assertEqual(self.call("DELETE", f"/api/goals/{self.gid}", headers={"X-Office-Admin": "wrong"})[0], 403)
        self.assertEqual(self.call("DELETE", f"/api/goals/{self.gid}", headers={"X-Office-Admin": self.admin})[0], 200)
        self.assertIsNone(db.get_goal(self.gid))

    def test_the_operator_can_reset(self):
        self.assertEqual(self.call("POST", "/api/reset", headers={"X-Office-Admin": self.admin})[0], 200)
        self.assertEqual(db.list_goals(50), [])
