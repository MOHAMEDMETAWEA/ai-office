"""A success must not be painted in the error colour. The toast once was, for every message."""
import os, tempfile, threading, unittest

from office import server
from tests.helpers import fresh

SHOTS = os.path.join(tempfile.gettempdir(), "office_shots")
os.makedirs(SHOTS, exist_ok=True)

ACCENT = "rgb(94, 234, 212)"
ERROR = "rgb(248, 113, 113)"


class Toast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fresh(); cls.srv = server.make_server("127.0.0.1", 0)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.br = cls.pw.chromium.launch(**({"executable_path": os.environ["CHROME_PATH"], "args": ["--no-sandbox"]} if os.environ.get("CHROME_PATH") else {}))
        cls.pg = cls.br.new_page(viewport={"width": 390, "height": 844})
        cls.pg.goto(cls.url)
        cls.pg.wait_for_function("window.__office && window.__office.live")

    @classmethod
    def tearDownClass(cls):
        cls.br.close(); cls.pw.stop(); cls.srv.shutdown(); cls.srv.server_close()

    def _bg(self, message, kind=None):
        self.pg.evaluate("([m,k])=>toast(m,k)", [message, kind])
        self.pg.wait_for_timeout(150)
        return self.pg.evaluate("getComputedStyle(document.querySelector('#toast')).backgroundColor")

    def test_a_success_toast_is_not_the_error_colour(self):
        self.assertEqual(self._bg("Switched workspace"), ACCENT)

    def test_a_failure_toast_is_the_error_colour(self):
        self.assertEqual(self._bg("that did not work", "err"), ERROR)

    def test_the_toast_does_not_stay_on_screen(self):
        self._bg("Switched workspace")
        self.pg.wait_for_timeout(5300)
        self.assertEqual(self.pg.evaluate("getComputedStyle(document.querySelector('#toast')).display"), "none")
