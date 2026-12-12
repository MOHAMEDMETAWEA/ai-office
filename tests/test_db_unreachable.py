"""A wrong connection string must not take the service down.

The dangerous case is not DATABASE_URL unset, which keeps SQLite; it is set and broken, which is what a bad
paste produces. The process has to stay up and say so, because a crash loop cannot be read and a running
service that answers 503 can be fixed by changing one variable."""
import http.client, json, threading, unittest

from office import config, server


class TheServiceSurvivesABadConnectionString(unittest.TestCase):
    def setUp(self):
        self._url = config.DATABASE_URL
        config.DATABASE_URL = "postgresql://nobody:wrong@127.0.0.1:1/nothing"   # nothing listens on port 1
        self.addCleanup(setattr, config, "DATABASE_URL", self._url)
        self.addCleanup(setattr, server, "DB_DOWN", "")
        self.srv = server.make_server("127.0.0.1", 0)          # must not raise
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()

    def call(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("GET", path); r = c.getresponse(); b = r.read(); c.close()
        try: return r.status, json.loads(b)
        except ValueError: return r.status, b

    def test_the_server_starts_and_says_the_database_is_unreachable(self):
        self.assertTrue(server.DB_DOWN, "the failure should be recorded, not swallowed")
        s, b = self.call("/api/health")
        self.assertEqual(s, 503)
        self.assertFalse(b["ok"])
        self.assertTrue(b["database"], "the health answer should carry the reason")
        self.assertIn("unreachable", b["note"].lower())

    def test_every_other_route_says_so_plainly(self):
        s, b = self.call("/api/state")
        self.assertEqual(s, 503)
        self.assertIn("database is unreachable", b["error"])
        self.assertIn("not a problem with your work", b["error"])


if __name__ == "__main__": unittest.main()
