import os, tempfile, threading, time, unittest
from office import config, db, server
from tests.helpers import fresh

# Quarantined, not deleted: this module drives a real Chromium through playwright, and a machine without that
# browser (or without the time to launch it) cannot run it at all. The dependency is named in the skip reason and
# the module is counted as skipped, so "the suite is green" never quietly means "the UI tests did not run".
# Run them with OFFICE_UI_TESTS=1 on a machine that has `playwright install chromium` (CI does).
_UI_ENABLED = os.environ.get("OFFICE_UI_TESTS") == "1"
try:
    if _UI_ENABLED:
        from playwright.sync_api import sync_playwright
except Exception:                                     # the package is there but not the browser
    _UI_ENABLED = False

_ACCT_SAVED = {}


def _restore_accounts_flags():
    """Put the account flags back the way this module found them, however the class ends."""
    config.ACCOUNTS = _ACCT_SAVED.get("accounts", config.ACCOUNTS)
    config.ACCOUNTS_DB = _ACCT_SAVED.get("accounts_db", config.ACCOUNTS_DB)
    if server._accounts is not None:
        server._accounts = None


SHOTS = os.path.join(tempfile.gettempdir(), "office_shots")
os.makedirs(SHOTS, exist_ok=True)

@unittest.skipUnless(_UI_ENABLED, "quarantined: needs a Chromium browser (playwright); run with OFFICE_UI_TESTS=1")
class UI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fresh(); cls.srv = server.make_server("127.0.0.1", 0); threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        cls.pw = sync_playwright().start(); cls.br = cls.pw.chromium.launch(**({"executable_path": os.environ["CHROME_PATH"], "args": ["--no-sandbox"]} if os.environ.get("CHROME_PATH") else {}))
        cls.ctx = cls.br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        cls.pg = cls.ctx.new_page(); cls.errors = []
        cls.pg.on("console", lambda m: cls.errors.append(m.text) if m.type == "error" else None); cls.pg.on("pageerror", lambda e: cls.errors.append(str(e)))
        cls.pg.goto(cls.url); cls.pg.wait_for_function("window.__office && window.__office.live && Object.keys(window.__office.AV).length==9")
    @classmethod
    def tearDownClass(cls): cls.br.close(); cls.pw.stop(); cls.srv.shutdown(); cls.srv.server_close()

    def test_1_scene_loaded(self):
        pg = self.pg; time.sleep(0.5)
        self.assertTrue(pg.evaluate("document.getElementById('conn').classList.contains('on')"))
        self.assertEqual(pg.evaluate("Object.keys(__office.AV).length"), 9)
        self.assertEqual(pg.locator("#tabs button").count(), 9)
        # canvas actually has drawn pixels (not blank)
        self.assertGreater(pg.evaluate("(()=>{const c=document.getElementById('cv'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let n=0;for(let i=3;i<d.length;i+=4*50)if(d[i]>0)n++;return n})()"), 500)
        pg.screenshot(path=f"{SHOTS}/1_office.png")

    def test_2_goal_run_animates_and_fills_board(self):
        pg = self.pg; pg.fill("#goal", "Launch a campaign for a new coffee brand"); pg.click("#run")
        pg.wait_for_function("document.querySelectorAll('#goals .chip.done').length>=1", timeout=20000)
        pg.click("#tabs button[data-t=tasks]"); self.assertEqual(pg.locator("#tasks .item").count(), 4)
        self.assertEqual(pg.locator("#tasks .card .chip.done").count(), 4)
        pg.click("#tabs button[data-t=goal]"); self.assertIn("CEO report", pg.text_content("#goals"))
        pg.screenshot(path=f"{SHOTS}/2_after_goal.png")

    def test_2b_task_card_opens_rendered_deliverable(self):
        pg = self.pg; pg.click("#tabs button[data-t=tasks]")
        pg.locator("#tasks .card", has_text="Draft headline options").click()
        pg.wait_for_selector("#modal.on #mt-out .doc h1")
        self.assertIn("Headline options", pg.inner_text("#mt-out")); self.assertGreaterEqual(pg.locator("#mt-out li").count(), 5)
        pg.screenshot(path=f"{SHOTS}/2b_deliverable.png")
        pg.click("[data-mt=brief]"); self.assertIn("headlines", pg.inner_text("#mt-brief")); pg.keyboard.press("Escape")
        self.assertFalse(pg.evaluate("document.getElementById('modal').classList.contains('on')"))
        pg.click("#tabs button[data-t=tasks]"); pg.locator("#tasks .card", has_text="Storyboard").click()
        pg.wait_for_selector("#mt-out table"); self.assertEqual(pg.locator("#mt-out tr").count(), 6); pg.keyboard.press("Escape")
        pg.click("#tabs button[data-t=goal]")

    def test_2c_skills_tab_mode_badge_and_revision(self):
        pg = self.pg
        self.assertIn("mock", pg.locator("#modebadge").inner_text().lower())
        pg.click('#tabs button[data-t="skills"]'); pg.wait_for_selector(".sk")
        self.assertGreaterEqual(pg.locator(".sk").count(), 31)
        pg.fill("#skfilter", "prd"); self.assertEqual(pg.locator(".sk").count(), 1)
        pg.click(".sk"); pg.wait_for_selector("#sheet .md h2"); self.assertIn("Acceptance criteria", pg.inner_text("#sheet"))
        pg.click("#mclose"); pg.fill("#skfilter", "")
        pg.click('#tabs button[data-t="tasks"]'); pg.wait_for_selector("button[data-task]")
        pg.click("button[data-task]"); pg.wait_for_selector("#mrev")
        pg.fill("#mfb", "Make it shorter"); pg.screenshot(path=f"{SHOTS}/2c_revise.png"); pg.click("#mrev")
        pg.wait_for_function("!document.getElementById('modal').classList.contains('on')")
        pg.click('#tabs button[data-t="goal"]')

    def test_2d_search_add_skill_and_zip(self):
        pg = self.pg; pg.click("#tabs button[data-t=tasks]"); pg.fill("#q", "headline"); pg.click("#qgo")
        pg.wait_for_selector("#qres button[data-task]", timeout=5000); self.assertIn("result", pg.inner_text("#qres"))
        pg.screenshot(path=f"{SHOTS}/9_search.png")
        pg.click("#tabs button[data-t=skills]"); pg.click("#skadd summary")
        pg.fill("#skn", "ui-made-skill"); pg.fill("#skd", "Made in the UI."); pg.fill("#skb", "# UI skill\n1. Do one careful thing.\n2. Say what you could not check.")
        pg.click("#sksave"); pg.wait_for_function("document.querySelectorAll('.sk').length>=29", timeout=5000)
        pg.screenshot(path=f"{SHOTS}/10_add_skill.png")
        pg.click("#tabs button[data-t=goal]")
        with pg.expect_download(timeout=8000) as d: pg.click("button[data-zip] >> nth=0")
        self.assertTrue(d.value.suggested_filename.endswith(".zip"))

    def test_3_avatars_walk_during_goal(self):
        pg = self.pg; pg.evaluate("window.__calm=true"); pg.fill("#goal", "Another goal to watch movement"); pg.click("#run")
        moved = pg.wait_for_function("Object.values(__office.AV).some(a=>a.walk||Math.abs(a.x-a.hx)>.2)", timeout=20000)
        self.assertTrue(moved); pg.screenshot(path=f"{SHOTS}/3_walking.png")
        pg.wait_for_function("Object.values(__office.AV).every(a=>!a.walk && Math.abs(a.x-a.hx)<.1)", timeout=30000)   # all return to desks

    def test_3b_ambient_coffee_runs(self):
        pg = self.pg; pg.evaluate("window.__calm=false"); self.assertTrue(pg.evaluate("typeof ambient==='function'"))

    def test_4_hiring_approval_flow(self):
        pg = self.pg; n0 = len(db.list_employees()); pg.fill("#goal", "hire a social media manager"); pg.click("#run")
        pg.wait_for_function("document.querySelector('#tabs .badge')", timeout=20000); self.assertEqual(pg.inner_text("#tabs .badge"), "1")
        pg.click("#tabs button[data-t=appr]"); self.assertIn("Dina", pg.inner_text("#appr")); pg.screenshot(path=f"{SHOTS}/4_approval.png")
        pg.click("button[data-ap=approve]")
        pg.wait_for_function(f"Object.keys(__office.AV).length=={n0 + 1}", timeout=10000)
        self.assertEqual(len(db.list_employees()), n0 + 1); pg.wait_for_function("!document.querySelector('#tabs .badge')")
        pg.wait_for_function("(()=>{const a=Object.values(__office.AV).find(a=>a.name==='Dina');return a&&Math.abs(a.x-a.hx)<.1&&Math.abs(a.y-a.hy)<.1})()", timeout=15000)  # walked in from the door
        pg.screenshot(path=f"{SHOTS}/5_new_hire.png")

    def test_5_chat_with_employee_and_avatar_click(self):
        pg = self.pg; pg.click("#tabs button[data-t=chat]")
        pg.select_option("#who", label="Sara — Copywriter"); pg.fill("#msg", "hello Sara"); pg.click("#send")
        pg.wait_for_function("document.querySelectorAll('#log .msg.a').length>=1 && !document.querySelector('#log .msg.a').textContent.includes('…')", timeout=10000)
        self.assertIn("Copywriter", pg.inner_text("#log")); pg.screenshot(path=f"{SHOTS}/6_chat.png")
        # clicking an avatar on the canvas opens that employee's chat
        pg.click("#tabs button[data-t=goal]")
        pos = pg.evaluate("(()=>{const a=Object.values(__office.AV).find(a=>a.name==='Ziad');const r=document.getElementById('cv').getBoundingClientRect();return[a.hit[0]/2+a.hit[2]/2+r.left,(a.hit[1]+a.hit[3])/2+r.top]})()")
        pg.mouse.click(*pos); self.assertEqual(pg.evaluate("document.getElementById('who').selectedOptions[0].textContent"), "Ziad — Video Editor")

    def test_6_meeting_gathers_avatars(self):
        config.MOCK_DELAY = 0.6; pg = self.pg; pg.click("#tabs button[data-t=meet]")
        for n in ("Sara", "Mona"): pg.locator("#plist label", has_text=n).locator("input").check()
        pg.fill("#topic", "Q1 priorities"); pg.click("#mstart")
        pg.wait_for_function("Object.values(__office.AV).filter(a=>a.meet && a.x>14).length>=3", timeout=20000); pg.screenshot(path=f"{SHOTS}/7_meeting.png")
        pg.wait_for_function("document.getElementById('mlog').textContent.includes('Summary:')", timeout=40000); self.assertEqual(pg.locator("#mlog .msg").count(), 8)
        pg.wait_for_function("Object.values(__office.AV).every(a=>!a.meet)"); config.MOCK_DELAY = 0.0

    def test_6b_speech_bubbles_never_overlap(self):
        pg = self.ctx.new_page(); pg.goto(self.url); pg.wait_for_function("window.__office && window.__office.live && Object.keys(window.__office.AV).length>=9")
        ov = "(a,b,g)=>a[0]<b[2]+g&&a[2]>b[0]-g&&a[1]<b[3]+g&&a[3]>b[1]-g"
        # pure layout: eight bubbles all anchored at the same spot must land apart and inside the canvas
        res = pg.evaluate("""(()=>{const bs=[...Array(8)].map((_,i)=>({a:{id:'e'+i},ls:['x'],bw:150,bh:60,fs:12,ax:300,ay:300}));
          const p=layoutBubbles(bs,[{a:null,r:[270,290,330,330]}],640,480).map(q=>q.r);return p})()""")
        self.assertEqual(len(res), 8)
        for i, r in enumerate(res):
            self.assertTrue(r[0] >= 0 and r[1] >= 0 and r[2] <= 640 and r[3] <= 480)
            self.assertFalse(r[0] < 330 and r[2] > 270 and r[1] < 330 and r[3] > 290, "covers the speaker")
            for q in res[i + 1:]: self.assertFalse(r[0] < q[2] and r[2] > q[0] and r[1] < q[3] and r[3] > q[1], "bubbles overlap")
        # live scene on a desktop canvas: every employee speaks a long line at once
        pg.set_viewport_size({"width": 1280, "height": 720}); time.sleep(0.5)
        pg.evaluate("""(()=>{const L='This is a deliberately long line so the bubble has to wrap onto several rows and still stay readable for everyone';
          Object.values(__office.AV).forEach((a,i)=>{a.meet=true;a.cur=null;a.q=[{x:SPOTS[i%8].x,y:SPOTS[i%8].y,dwell:0}];a.bub=L;a.bt=performance.now()+60000})})()""")
        pg.wait_for_function("Object.values(__office.AV).filter(a=>a.x>14).length>=8", timeout=20000)
        out = pg.evaluate("""(async()=>{const L='Another long line, so every employee is speaking at the same moment in the meeting room';
          Object.values(__office.AV).forEach(a=>{a.bub=L;a.bt=performance.now()+60000});await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));const B=__office.bubbles,A=Object.values(__office.AV);const hit=(a,b)=>a[0]<b[2]+1&&a[2]>b[0]-1&&a[1]<b[3]+1&&a[3]>b[1]-1;let bb=0,cov=0;
          for(let i=0;i<B.length;i++){for(let j=i+1;j<B.length;j++)if(hit(B[i].r,B[j].r))bb++;
            A.forEach(a=>{if(a.lr&&hit(B[i].r,a.lr))cov++;if(hit(B[i].r,[a.bx-6,a.hY,a.bx+6,a.by]))cov++})}
          return {n:B.length,bb,cov,inside:B.every(b=>b.r[0]>=0&&b.r[1]>=0&&b.r[2]<=document.getElementById('cv').clientWidth&&b.r[3]<=document.getElementById('cv').clientHeight)}})()""")
        pg.screenshot(path=f"{SHOTS}/7b_bubbles.png")
        # The office shows three bubbles, not one per speaker: nine boxes over nine avatars is a pile, not a
        # conversation, and it covers the people it is describing. The rest are counted, not drawn.
        self.assertEqual(out["n"], 3, "the office should show the three most recent speakers")
        self.assertEqual(out["bb"], 0); self.assertEqual(out["cov"], 0); self.assertTrue(out["inside"])
        # the chip counts the speakers in the room, so it is compared with the room rather than with a literal:
        # the seed decides how many employees there are, and a hardcoded number asserts the seed, not the chip.
        self.assertEqual(pg.inner_text("#speaking").strip(),
                         f"{pg.evaluate('Object.keys(__office.AV).length')} speaking")
        # phone-sized canvas: three speakers at once
        # three speakers is under the cap: all three are drawn and nothing is counted as hidden
        pg.evaluate("""(async()=>{const A=Object.values(__office.AV);A.forEach((a,i)=>{a.bub=i<3?'A fairly long line from one of the employees':'';a.bt=i<3?performance.now()+60000:0});
          await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))})()""")
        time.sleep(0.4); pg.screenshot(path=f"{SHOTS}/7c_three_bubbles.png")
        self.assertEqual(pg.evaluate("__office.bubbles.length"), 3)
        self.assertEqual(pg.inner_text("#speaking").strip(), "")
        pg.set_viewport_size({"width": 390, "height": 844}); time.sleep(0.5)
        three = pg.evaluate("""(async()=>{const A=Object.values(__office.AV);A.forEach((a,i)=>{a.bub=i%4===0?'A fairly long line from one of the employees in the meeting':'';a.bt=i%4===0?performance.now()+60000:0});
          await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));const B=__office.bubbles;const hit=(a,b)=>a[0]<b[2]&&a[2]>b[0]&&a[1]<b[3]&&a[3]>b[1];let n=0;
          for(let i=0;i<B.length;i++)for(let j=i+1;j<B.length;j++)if(hit(B[i].r,B[j].r))n++;return {c:B.length,n}})()""")
        self.assertGreaterEqual(three["c"], 3); self.assertEqual(three["n"], 0)
        # The phone viewport was left in place, so every test after this one ran at 390px wide and clicked
        # controls the responsive layout hides. A test that changes the window owes the next one the old size.
        pg.set_viewport_size({"width": 1280, "height": 900}); time.sleep(0.3)
        pg.close()

    def test_7_floor_plan_stats_and_schedules(self):
        pg = self.pg; pg.click("#view"); time.sleep(0.4); pg.screenshot(path=f"{SHOTS}/8_floorplan.png"); self.assertEqual(pg.inner_text("#view"), "Office view"); pg.click("#view")
        pg.click("#tabs button[data-t=stats]"); self.assertIn("Total", pg.inner_text("#stats")); self.assertEqual(pg.locator("#sched .item").count(), 2)
        pg.locator("button[data-sc=toggle]").first.click(); pg.wait_for_function("document.querySelector('button[data-sc=toggle]').textContent==='Disable'")
        pg.screenshot(path=f"{SHOTS}/9_stats.png")

    def test_7b_zoom_and_pan(self):
        pg = self.pg; k0 = pg.evaluate("1"); z0 = pg.evaluate("Z")
        pg.click("#zoom button[data-z='+']"); self.assertGreater(pg.evaluate("Z"), z0)
        pg.evaluate("scrollTo(0,0)"); pg.mouse.move(150, 200); pg.mouse.down(); pg.mouse.move(210, 240, steps=5); pg.mouse.up(); self.assertNotEqual(pg.evaluate("panX"), 0)
        pg.click("#zoom button[data-z='r']"); self.assertEqual(pg.evaluate("[panX,panY]"), [0, 0]); pg.screenshot(path=f"{SHOTS}/10_zoom.png")

    def test_8_no_console_errors_and_xss_safe(self):
        pg = self.pg; pg.click("#tabs button[data-t=chat]"); pg.fill("#msg", "<img src=x onerror=window.__xss=1>"); pg.click("#send")
        pg.wait_for_function("!document.querySelector('#log .msg.a:last-child').textContent.includes('…')", timeout=10000)
        self.assertFalse(pg.evaluate("!!window.__xss")); self.assertEqual(pg.locator("#log img").count(), 0)
        self.assertEqual(self.errors, [])



class UIPolish(UI):
    """v1.8 polish: keyboard shortcuts, accessible tabs, run-again button, shortcuts sheet."""
    def test_9_shortcuts_and_a11y(self):
        pg = self.pg; pg.click("body", position={"x": 5, "y": 300})
        self.assertEqual(pg.locator("#tabs[role=tablist] button[role=tab]").count(), 9)
        pg.keyboard.press("2"); self.assertEqual(pg.get_attribute("#tabs button[data-t=tasks]", "aria-selected"), "true")
        pg.keyboard.press("1"); pg.keyboard.press("/"); self.assertEqual(pg.evaluate("document.activeElement.id"), "goal")
        pg.keyboard.press("Escape"); pg.click("body", position={"x": 5, "y": 300}); pg.keyboard.press("?")
        self.assertTrue(pg.evaluate("document.getElementById('modal').classList.contains('on')")); pg.keyboard.press("Escape")
        self.assertFalse(pg.evaluate("document.getElementById('modal').classList.contains('on')"))
        self.assertEqual(pg.get_attribute("#cv", "role"), "img")

    def test_9b_run_again(self):
        pg = self.pg; pg.click("#tabs button[data-t=goal]"); pg.fill("#goal", "Prepare my morning brief"); pg.click("#run")
        pg.wait_for_function("document.querySelectorAll('#goals [data-rerun]').length>=1", timeout=30000)
        n = pg.locator("#goals .goal").count(); pg.locator("#goals [data-rerun]").first.click()
        pg.wait_for_function(f"document.querySelectorAll('#goals .goal').length>{n}", timeout=15000)

    def test_9c_palette(self):
        pg = self.pg; pg.keyboard.press("Control+k")
        self.assertTrue(pg.evaluate("document.getElementById('pal').classList.contains('on')"))
        pg.keyboard.type("stats"); pg.keyboard.press("Enter")
        self.assertEqual(pg.get_attribute("#tabs button[data-t=stats]", "aria-selected"), "true")
        self.assertFalse(pg.evaluate("document.getElementById('pal').classList.contains('on')"))
        pg.keyboard.press("Control+k"); pg.keyboard.press("Escape")
        self.assertFalse(pg.evaluate("document.getElementById('pal').classList.contains('on')"))

    def test_9d_timeline(self):
        pg = self.pg; pg.click("#tabs button[data-t=goal]"); pg.fill("#goal", "Prepare my morning brief"); pg.click("#run")
        pg.wait_for_function("document.querySelectorAll('#goals .goal').length>=1", timeout=30000)
        pg.wait_for_function("window.__office.D.tasks.length>=1", timeout=30000)
        pg.click("#tabs button[data-t=time]")
        pg.wait_for_function("document.querySelectorAll('#tl .r').length>=1", timeout=15000)
        pg.click("#tlplay"); pg.wait_for_timeout(500)
        self.assertEqual(self.errors, [])
    def test_9e_team_catalog(self):
        pg = self.pg; pg.click("#tabs button[data-t=team]")
        pg.wait_for_function("document.querySelectorAll('#catalog .item').length==10", timeout=15000)
        n0 = pg.evaluate("window.__office.D.employees.length")
        pg.click("button[data-hire=legal]")
        pg.wait_for_function("document.querySelector('button[data-hire=legal]').textContent.includes('Waiting')", timeout=15000)
        self.assertEqual(pg.evaluate("window.__office.D.employees.length"), n0)     # not hired before approval
        pg.click("#tabs button[data-t=appr]"); pg.click("#appr .item:has-text('Legal Advisor') button[data-ap=approve]")
        pg.wait_for_function(f"window.__office.D.employees.length=={n0+1}", timeout=15000)
        pg.click("#tabs button[data-t=team]")
        pg.wait_for_function("document.querySelector('button[data-hire=legal]').textContent.includes('On the team')", timeout=15000)
        self.assertEqual(self.errors, [])

    def test_9f_company_onboarding(self):
        pg = self.pg; pg.click("#tabs button[data-t=team]")
        pg.wait_for_function("document.querySelectorAll('#cotype option').length>1 && document.querySelectorAll('#catalog .item').length==10", timeout=15000)
        # No hardcoded owner any more: an office nobody has named yet has no owner, rather than one person's name.
        self.assertEqual(pg.input_value("#coowner"), "")
        pg.fill("#coowner", "Mohamed M"); pg.fill("#coname", "Nile Shop"); pg.select_option("#cotype", "ecommerce"); pg.click("#cosave")
        pg.wait_for_function("document.getElementById('sub').textContent=='Nile Shop' && document.getElementById('coteam')", timeout=15000)
        # The header name and the OWNER global come from two different places: #sub is drawn from the save response
        # and OWNER is set inside renderCompany, which fetches /api/company after the save. Reading OWNER at the
        # moment #sub changes caught it still holding "" and failed run 198, then passed on the next identical run.
        # Poll for the value we know is coming, then assert it (RUNBOOK: never read once for a value in flight).
        pg.wait_for_function("OWNER==='Mohamed M'", timeout=15000)
        self.assertEqual(pg.evaluate("OWNER"), "Mohamed M")
        n0 = pg.evaluate("window.__office.D.employees.length"); a0 = pg.evaluate("window.__office.D.approvals.length")
        pg.click("#coteam")
        pg.wait_for_function(f"window.__office.D.approvals.length>{a0}", timeout=15000)
        self.assertEqual(pg.evaluate("window.__office.D.employees.length"), n0)     # still nothing hired
        self.assertEqual(self.errors, [])

    def test_9g_arabic_rtl_toggle(self):
        pg = self.pg
        try:
            pg.click("#lang")
            self.assertEqual(pg.evaluate("document.documentElement.dir"), "rtl")
            self.assertEqual(pg.text_content("#tabs button[data-t=goal] span"), "الهدف")
            self.assertIn("نفّذ", pg.text_content("#run"))
            self.assertEqual(pg.get_attribute("#goal", "placeholder"), "مثال: أطلق حملة لعلامة قهوة")
            pg.click("#tabs button[data-t=team]")
            pg.wait_for_function("document.querySelectorAll('#catalog .item').length==10", timeout=15000)
            self.assertIn("مندوب مبيعات", pg.text_content("#catalog"))            # role names translated
            self.assertIn("يجهّز مكالمات المبيعات", pg.text_content("#catalog"))   # catalog description translated
            pg.reload(); pg.wait_for_function("window.__office && window.__office.live")
            self.assertEqual(pg.evaluate("document.documentElement.dir"), "rtl")   # choice persists
            pg.click("#lang")
            self.assertEqual(pg.evaluate("document.documentElement.dir"), "ltr")
            self.assertEqual(pg.text_content("#tabs button[data-t=goal] span"), "Goal")
            self.assertEqual(self.errors, [])
        finally:
            pg.evaluate("localStorage.removeItem('lang')")

    def test_9h_no_horizontal_overflow_mobile_en_and_ar(self):
        pg = self.pg; old = pg.viewport_size
        JS = "(()=>{const W=390,bad=[];document.querySelectorAll('body *').forEach(e=>{const r=e.getBoundingClientRect();if(r.width&&(r.right>W+1||r.left<-1)&&!e.closest('canvas'))bad.push(e.tagName+'#'+e.id)});return [document.documentElement.scrollWidth,bad.slice(0,5)]})()"
        try:
            pg.set_viewport_size({"width": 390, "height": 844})
            for lang in ("en", "ar"):
                if lang == "ar": pg.click("#lang")
                for tab in ("goal", "tasks", "chat", "meet", "skills", "appr", "stats", "time", "team"):
                    pg.click(f"#tabs button[data-t={tab}]"); pg.wait_for_timeout(250)
                    w, bad = pg.evaluate(JS)
                    self.assertEqual((w, bad), (390, []), f"{lang}/{tab}")
        finally:
            pg.evaluate("localStorage.removeItem('lang')"); pg.reload(); pg.wait_for_function("window.__office && window.__office.live")
            pg.set_viewport_size(old)
if __name__ == "__main__": unittest.main()


@unittest.skipUnless(_UI_ENABLED, "quarantined: needs a Chromium browser (playwright); run with OFFICE_UI_TESTS=1")
class FirstRunUI(unittest.TestCase):
    """A brand-new account meets one screen that carries it to a working office.

    The screen is the first thing a customer sees, so the test walks it the way a person would: sign
    up, pick what the business does, approve the suggested team in one go, then run a job and watch
    the card say what is happening instead of going blank. It also holds the two things a passing
    text assertion cannot see: that the composer waits its turn, and that nothing runs off a phone.
    """

    @classmethod
    def setUpClass(cls):
        fresh()
        cls._acct_was, cls._acct_db_was = config.ACCOUNTS, config.ACCOUNTS_DB
        _ACCT_SAVED["accounts"], _ACCT_SAVED["accounts_db"] = cls._acct_was, cls._acct_db_was
        if config.ACCOUNTS:
            raise AssertionError("config.ACCOUNTS was already on before this class started: an earlier test module "
                                 "leaked it. Fix the leaker, not this line.")
        # Registered before anything that can fail. A class whose setUp fails never runs tearDownClass, and a leaked
        # ACCOUNTS=True turns every later API test into a 401: on 13 Dec that produced 32 failures and 17 errors in
        # one run, none of them the real problem.
        cls.addClassCleanup(_restore_accounts_flags)
        config.ACCOUNTS = True
        config.ACCOUNTS_DB = config.DB_PATH.replace(".db", "-accounts.db")
        cls.srv = server.make_server("127.0.0.1", 0)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/"
        cls.pw = sync_playwright().start()
        # Register the teardown the moment the driver exists. A setUpClass that fails never runs tearDownClass, and
        # the leftover playwright loop made every later UI class fail with "Sync API inside the asyncio loop": one
        # real failure became three, and the other two said nothing about the product.
        cls.addClassCleanup(cls.pw.stop)
        cls.br = cls.pw.chromium.launch(**({"executable_path": os.environ["CHROME_PATH"], "args": ["--no-sandbox"]} if os.environ.get("CHROME_PATH") else {}))
        cls.addClassCleanup(cls.br.close)
        cls.ctx = cls.br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        cls.pg = cls.ctx.new_page()
        cls.errors = []
        cls.pg.on("pageerror", lambda e: cls.errors.append(str(e)))
        cls.pg.goto(cls.url)
        # A visitor is read-only now, so there is no setup wizard to wait for: the page opens on a real goal that
        # already ran. Waiting for the wizard timed out and took the whole class down with it.
        cls.pg.wait_for_function("document.querySelector('#goals') && document.querySelector('#goals').innerText.trim().length > 20", timeout=30000)

    @classmethod
    def tearDownClass(cls):
        # The browser and the driver are closed by the class cleanups registered in setUpClass, which also run when
        # setUpClass itself fails. Closing them here as well stopped playwright twice and the second stop raised.
        cls.srv.shutdown(); cls.srv.server_close()
        config.ACCOUNTS, config.ACCOUNTS_DB = cls._acct_was, cls._acct_db_was
        if server._accounts is not None: server._accounts = None

    def test_first_run_takes_a_new_account_to_a_working_office(self):
        pg = self.pg
        pg.click("#asin")
        pg.fill("#aem", "first-run@example.com"); pg.fill("#apw", "First-run-pass-1")
        pg.fill("#anm", "Mostafa"); pg.fill("#aco", "Nile Coffee")
        pg.click("#aup")
        pg.wait_for_selector("#amsg b", timeout=30000)            # the one-time recovery code
        pg.click("#mclose")

        pg.wait_for_selector("#setup .setup", timeout=30000)
        self.assertIn("Set up your office", pg.text_content("#setup"))
        # one thing to do on the first screen: the normal composer waits its turn
        self.assertFalse(pg.is_visible("#goal"))
        self.assertFalse(pg.is_visible("#run"))

        self.assertTrue(pg.is_disabled("#su-go"))                 # cannot continue without a business type
        pg.click("[data-su-type]")
        self.assertFalse(pg.is_disabled("#su-go"))
        pg.fill("#su-name", "Nile Coffee")                        # a company with no name is refused, and the card says so
        pg.fill("#su-owner", "Mostafa")
        pg.click("#su-go")

        pg.wait_for_selector("#su-approve", timeout=30000)
        self.assertIn("Approve all", pg.text_content("#su-approve"))
        pg.click("#su-approve")
        pg.wait_for_function("document.querySelector('#setup').textContent.includes('Your office is ready')", timeout=40000)
        self.assertGreater(pg.evaluate("__office.D.employees.length"), 9)   # the approved team is on the floor

        # nothing runs off the side of a phone, measured rather than eyeballed
        for width in (390, 320):
            pg.set_viewport_size({"width": width, "height": 844})
            fits = pg.evaluate("""(()=>{const d=document.documentElement,c=document.querySelector('#setup .setup').getBoundingClientRect();
                return {sw:d.scrollWidth,iw:window.innerWidth,right:Math.round(c.right)}})()""")
            self.assertLessEqual(fits["sw"], fits["iw"], f"page scrolls sideways at {width}px")
            self.assertLessEqual(fits["right"], fits["iw"], f"the setup card runs past the screen at {width}px")
            pg.screenshot(path=f"{SHOTS}/first_run_{width}.png")
        pg.set_viewport_size({"width": 390, "height": 844})

        pg.fill("#su-goal", "Write a reply to a customer asking about delivery time")
        pg.click("#su-run")
        # the card says what is happening rather than going blank, from the first moment
        pg.wait_for_function("""(()=>{const t=document.querySelector('#setup').textContent;
            return t.includes('Your office is working')||t.includes('Your office is ready')})()""", timeout=30000)
        self.assertRegex(pg.text_content("#setup"), "planning the work now|tasks done|ready")
        pg.wait_for_function("window.__office.D.goals.length>=1", timeout=30000)
        self.assertEqual(self.errors, [])


def tearDownModule():
    # Runs after this module's last test: if the module left config changed, the failure names this file rather
    # than showing up as a 401 in whichever module ran next.
    from tests import helpers
    helpers.assert_globals_clean(__name__)
