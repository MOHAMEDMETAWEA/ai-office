"""The health check asks now, and its answer can change.

On 21 Dec the page loaded and /api/health answered 503 for the life of the container: the database probe ran once at
startup, while the serverless database was still waking, and the result was written to a module flag that nothing ever
cleared. The keep-warm saw a dead service and the demo slept. A check that cannot become true again is not a check, so
the probe runs per request, names the dependency it verified, and clears the latch when that dependency answers.
"""
import http.client
import json
import threading
import unittest

from office import db, server
from tests.helpers import fresh


class Health(unittest.TestCase):
    def setUp(self):
        fresh()
        self.srv = server.make_server("127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()

    def call(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("GET", "/api/health")
        r = c.getresponse(); b = r.read(); c.close()
        return r.status, (json.loads(b) if b else {})

    def test_a_healthy_office_says_what_it_checked(self):
        code, body = self.call()
        self.assertEqual(code, 200)
        self.assertEqual(body.get("database"), "ok")
        self.assertIn("database", body.get("checked") or [])

    def test_a_failing_database_is_503_and_names_the_dependency(self):
        real = db.q1
        db.q1 = lambda *a, **k: (_ for _ in ()).throw(OSError("connection refused"))
        try:
            code, body = self.call()
        finally:
            db.q1 = real
        self.assertEqual(code, 503)
        self.assertIn("connection refused", body.get("database") or "")

    def test_the_verdict_clears_when_the_database_answers_again(self):
        real = db.q1
        db.q1 = lambda *a, **k: (_ for _ in ()).throw(OSError("connection refused"))
        try:
            self.call()
        finally:
            db.q1 = real
        self.assertNotEqual(server.DB_DOWN, "", "the failing probe did not record anything")
        code, body = self.call()
        self.assertEqual(code, 200, "the health check stayed red after the database came back")
        self.assertEqual(body.get("database"), "ok")
        self.assertEqual(server.DB_DOWN, "")


if __name__ == "__main__":
    unittest.main()
