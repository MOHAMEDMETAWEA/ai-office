"""A second account must never be drawn with the first account's state.

Two leaks on 13 Dec, both the same shape: the header kept the previous account's company name after a
switch, and the setup card believed a brand new account already had a business type because the previous
account's company was still cached in the page. Each was found by eye, after shipping. This test does the
thing the eye did, on every field at once, and it names the field and the value it found so the next person
does not have to hunt through ten of them.
"""
import os, threading, time, unittest

from office import config, server
from tests.helpers import fresh

# Every account-scoped thing the page draws, read in one go. Add to this list whenever a new account-scoped
# field is rendered: the point of the test is that the list is the whole surface, not a sample of it.
AUDIT_JS = """() => {
  const t = (s) => { const e = document.querySelector(s); return e ? (e.innerText || e.textContent || '').trim() : '' };
  const v = (s) => { const e = document.querySelector(s); return e ? e.value : null };
  return {
    signed_in: t('#acct'),
    setup_stage: t('#setup h2'),
    setup_name: v('#su-name'),
    setup_owner: v('#su-owner'),
    goals: document.querySelectorAll('#goals .goal').length,
    goal_texts: [...document.querySelectorAll('#goals .goal .t')].map(e => e.textContent.trim()),
    tasks: document.querySelectorAll('#tasks .item').length,
    feed: t('#feed'),
    ticker: t('#ticker'),
  };
}"""


_SAVED = {}


def _restore_globals():
    """Put the process back the way it was found.

    Registered as a class cleanup before anything else in setUpClass runs, because a class whose setUp fails never
    runs tearDownClass. On 13 Dec this class failed in setUp and left ACCOUNTS=True behind it, which turned every
    later API test into a 401: 32 failures and 17 errors in one run, none of them the real problem.
    """
    config.ACCOUNTS = _SAVED.get("accounts", config.ACCOUNTS)
    config.ACCOUNTS_DB = _SAVED.get("accounts_db", config.ACCOUNTS_DB)
    if server._accounts is not None:
        server._accounts = None


class AccountSwitch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _SAVED["accounts"] = config.ACCOUNTS
        _SAVED["accounts_db"] = config.ACCOUNTS_DB
        if config.ACCOUNTS:
            raise AssertionError("config.ACCOUNTS was already on before this class started: an earlier test module "
                                 "leaked it. Fix the leaker, not this line: a leaked flag turns every later API test "
                                 "into a 401 and hides the real failure.")
        cls.addClassCleanup(_restore_globals)          # first in, last out: runs even if the rest of setUp fails
        fresh()
        config.ACCOUNTS = True
        config.ACCOUNTS_DB = config.DB_PATH.replace(".db", "-switch.db")
        cls.srv = server.make_server("127.0.0.1", 0)
        cls.addClassCleanup(cls.srv.server_close)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.srv.shutdown)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.br = cls.pw.chromium.launch(**({"executable_path": os.environ["CHROME_PATH"], "args": ["--no-sandbox"]} if os.environ.get("CHROME_PATH") else {}))
        cls.addClassCleanup(cls.br.close)
        cls.pg = cls.br.new_page(viewport={"width": 390, "height": 844})
        cls.errors = []
        cls.pg.on("pageerror", lambda e: cls.errors.append(str(e)))
        cls.pg.goto(cls.url)
        # Wait for the page to boot before clicking anything: an early click on #asin lands before the handler is
        # bound, the sign-in sheet never opens, and the next wait fails on a hidden input with a 30s timeout.
        # Wait for the app to have booted, not for __office.live: with accounts on there is no demo stream until
        # someone signs in, so `live` stays false and waiting for it times out after 30s. The sign-in link is the
        # honest signal that the page is ready for the first click.
        cls.pg.wait_for_function("window.__office && document.querySelector('#asin')", timeout=30000)

    # --- helpers -------------------------------------------------------------------------------------
    def sign_up(self, email, password, name, company):
        pg = self.pg
        if pg.locator("#asout").count():            # an account is already signed in: leave it first
            pg.click("#asout"); pg.wait_for_selector("#asin", timeout=30000)
        pg.click("#asin")
        pg.wait_for_selector("#aem", state="visible", timeout=30000)
        pg.fill("#aem", email); pg.fill("#apw", password)
        pg.fill("#anm", name); pg.fill("#aco", company)
        pg.click("#aup")
        pg.wait_for_selector("#amsg b", timeout=30000)      # the one-time recovery code
        pg.click("#mclose")
        pg.wait_for_selector("#setup .setup", timeout=30000)

    def sign_in(self, email, password):
        pg = self.pg
        # Signing out closes the sheet; it does not open the sign-in form. The sheet's markup stays in the DOM after
        # closeModal, so waiting on #aem right after #asout finds a hidden input and times out after 30s - that is
        # what run 170 reported (64 x resolved to hidden). Leave first, then open the form on purpose.
        if pg.locator("#asout").count():
            pg.click("#asout")
            pg.wait_for_selector("#asin", timeout=30000)
        pg.click("#asin")
        pg.wait_for_selector("#aem", state="visible", timeout=30000)
        pg.fill("#aem", email); pg.fill("#apw", password)
        pg.click("#adoin")
        pg.wait_for_selector("#acct:has-text('Sign out')", timeout=30000)

    def audit(self, where, eventually=False, **expected):
        """Read every account-scoped field and hold each one against what this account actually holds.

        Signing back in makes the session live before doRefresh has filled the page, so the account chip says
        "Sign out" while the goals list is still empty. Reading the DOM at that instant says the account has nothing:
        run 191 reported "account A after switching back: goals showed 0, which this account never set" for an
        account that had one, and the next run of the same commit passed. Waiting for the data is not the same as
        waiting for the chip, so where the caller knows a value is coming it polls for it instead of reading once.
        A value that never arrives still fails, with the last reading in the message.
        """
        end = time.time() + 10
        while True:
            got = self.pg.evaluate(AUDIT_JS)
            ok = all((want(got.get(f)) if callable(want) else got.get(f) == want) for f, want in expected.items())
            if ok or not eventually or time.time() >= end:
                break
            time.sleep(0.25)
        for field, want in expected.items():
            have = got.get(field)
            if callable(want):
                self.assertTrue(want(have), f"{where}: {field} showed {have!r}, which this account never set")
            else:
                self.assertEqual(have, want, f"{where}: {field} showed {have!r} but this account holds {want!r}")
        return got

    # --- the test ------------------------------------------------------------------------------------
    def test_a_new_account_is_never_drawn_with_the_previous_accounts_state(self):
        pg = self.pg
        # account A: a full office, a business type, a finished goal, a feed with activity in it
        self.sign_up("switch-a@example.com", "Switch-a-pass-1", "Account A", "Alpha Coffee Roasters")
        pg.click("[data-su-type]")
        pg.fill("#su-name", "Alpha Coffee Roasters")
        pg.fill("#su-owner", "Account A")
        pg.click("#su-go")
        pg.wait_for_selector("#su-approve", timeout=40000)
        pg.click("#su-approve")
        pg.wait_for_function("document.querySelector('#setup').textContent.includes('Your office is ready')", timeout=60000)
        pg.fill("#su-goal", "Write a two-line reply to a customer asking when their order ships")
        pg.click("#su-run")
        pg.wait_for_function("document.querySelectorAll('#goals .goal').length >= 1", timeout=40000)
        a = self.audit("account A, right after its first goal", goals=lambda n: n >= 1)
        self.assertIn("Alpha Coffee Roasters", a["signed_in"], "account A: #acct should name its own company")

        # account B: a fresh signup with a company name and nothing else
        self.sign_up("switch-b@example.com", "Switch-b-pass-1", "Account B", "Beta Pottery Studio")
        b = self.audit(
            "account B right after signing up",
            setup_stage=lambda t: "set up your office" in (t or "").lower(),
            setup_name="Beta Pottery Studio",
            setup_owner="Account B",
            goals=0, tasks=0, feed="", ticker="",
        )
        self.assertIn("Beta Pottery Studio", b["signed_in"], "account B: #acct showed the wrong company")
        self.assertNotIn("alpha", str(b).lower(), "account B's page still contains something from account A")

        # back to A, then to B again: the second switch is where the cache is already warm
        self.sign_in("switch-a@example.com", "Switch-a-pass-1")
        self.audit("account A after switching back", eventually=True, goals=lambda n: n >= 1,
                   setup_name=lambda v: v in (None, "", "Alpha Coffee Roasters"))
        self.sign_in("switch-b@example.com", "Switch-b-pass-1")
        # The same read-once race the first audit was fixed for: signing in makes the session live before doRefresh
        # has filled the page, so one read can catch the setup card still empty. Poll for the same values instead of
        # reading once - the assertion does not change, only the patience behind it.
        self.audit(
            "account B after a second switch", eventually=True,
            setup_stage=lambda t: "set up your office" in (t or "").lower(),
            setup_name="Beta Pottery Studio",
            goals=0, tasks=0, feed="", ticker="",
        )
        self.assertEqual(self.errors, [], "the page logged errors during the switch")


def tearDownModule():
    # Runs after this module's last test: if the module left config changed, the failure names this file rather
    # than showing up as a 401 in whichever module ran next.
    from tests import helpers
    helpers.assert_globals_clean(__name__)
