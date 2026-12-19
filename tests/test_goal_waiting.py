"""A wait is a wait, at the task and at the goal.

The live board on 19 Dec showed a goal whose report said "3 tasks are waiting on the provider, they come back by
themselves, nothing was charged" while its own status said needs_attention - the product asking a customer to look
at something that needed nothing from them. Only work a person can act on makes a goal need attention.
"""
import time, unittest
from office import artefacts, db, orchestrator, server
from tests.helpers import fresh


def task(status):
    return {"id": "t_" + status, "status": status}


class AGoalStateFollowsItsTasks(unittest.TestCase):
    def test_one_finished_and_the_rest_parked_is_a_wait(self):
        self.assertEqual(orchestrator.goal_status([task("done"), task("waiting")], False), "queued")

    def test_everything_parked_is_a_wait(self):
        self.assertEqual(orchestrator.goal_status([task("waiting"), task("waiting")], False), "queued")

    def test_work_a_person_can_act_on_needs_attention(self):
        self.assertEqual(orchestrator.goal_status([task("done"), task("unproven")], False), "needs_attention")
        self.assertEqual(orchestrator.goal_status([task("blocked")], False), "needs_attention")

    def test_all_done_and_delivered_is_done(self):
        self.assertEqual(orchestrator.goal_status([task("done")], True), "done")


class ThePageNeverAsksForAttentionItDoesNotNeed(unittest.TestCase):
    def setUp(self):
        fresh()
        self.gm = db.employee_by_role("General Manager")

    def test_a_queued_goal_with_a_finished_file_reports_what_it_has(self):
        gid = db.create_goal("اكتب 3 نصائح لتسويق مقهى صغير، في ملف Word.")
        writer = db.create_task(gid, "Draft the tips", "write", self.gm["id"], self.gm["id"])
        artefacts.write(writer["id"], "tips.docx", "نصيحة واحدة")
        db.update_task(writer["id"], "done", "wrote it")
        db.x("UPDATE tasks SET artefact=? WHERE id=?", ("tips.docx", writer["id"]))
        parked = db.create_task(gid, "Review the tips", "review", self.gm["id"], self.gm["id"])
        db.update_task(parked["id"], "waiting", "the provider is not available right now")
        at = int(time.time()) + 3600
        db.meta_put(f"resume:{parked['id']}", str(at))
        db.update_goal(gid, "queued", "stale text that must not survive the read")

        g = server.goal_view(db.get_goal(gid))
        self.assertEqual(g["status"], "queued")
        self.assertEqual(g["resume_at"], at)
        self.assertIn("خلصت 1 من 2", g["report"])          # the finished file is in the sentence
        self.assertIn("tips.docx", g["report"])
        self.assertIn("مستنية المزوّد", g["report"])
        self.assertNotIn("اتخطّطت لسه", g["report"])        # nothing was "not planned yet"
        self.assertNotIn("stale text", g["report"])

    def test_a_planned_goal_with_everything_parked_says_so(self):
        """The live board showed four planned tasks, all parked, under a report saying nothing had been planned."""
        gid = db.create_goal("اكتب 3 نصائح في ملف Word")
        for title in ("Draft", "Create the file", "Validate the file"):
            t = db.create_task(gid, title, "write", self.gm["id"], self.gm["id"])
            db.update_task(t["id"], "waiting", "the provider is not available right now")
            db.meta_put(f"resume:{t['id']}", str(int(time.time()) + 3600))
        db.update_goal(gid, "queued", "stale")
        g = server.goal_view(db.get_goal(gid))
        self.assertEqual(g["status"], "queued")
        self.assertIn("خلصت 0 من 3", g["report"])
        self.assertIn("مستنية المزوّد", g["report"])
        self.assertNotIn("اتخطّطت لسه", g["report"])
        self.assertGreater(g["resume_at"], int(time.time()))

    def test_a_promise_to_come_back_does_not_outlive_the_wait(self):
        """The live board showed "it comes back around 00:25, nothing for you to do" under a goal whose tasks had
        already run and come back unproven. A promise with a time is not a report about what happened."""
        gid = db.create_goal("اكتب نصائح في ملف Word")
        ran = db.create_task(gid, "Draft", "write", self.gm["id"], self.gm["id"])
        db.update_task(ran["id"], "unproven", "ran, no proof")
        db.update_goal(gid, "needs_attention", "الهدف محفوظ في الطابور وهيرجع لوحده حوالي **2026-12-19 00:25**، ومش محتاج تعمله حاجة.")
        g = server.goal_view(db.get_goal(gid))
        self.assertEqual(g["status"], "needs_attention")
        self.assertNotIn("هيرجع لوحده", g["report"])
        self.assertIn("خلصت 0 من 1", g["report"])

    def test_a_goal_saved_by_an_older_build_is_read_as_the_wait_it_is(self):
        gid = db.create_goal("اكتب نصائح في ملف Word")
        done = db.create_task(gid, "Draft", "write", self.gm["id"], self.gm["id"])
        db.update_task(done["id"], "done", "wrote it")
        parked = db.create_task(gid, "Review", "review", self.gm["id"], self.gm["id"])
        db.update_task(parked["id"], "waiting", "provider unavailable")
        db.meta_put(f"resume:{parked['id']}", str(int(time.time()) + 3600))
        db.update_goal(gid, "needs_attention", "old text")      # what the previous build stored
        self.assertEqual(server.goal_view(db.get_goal(gid))["status"], "queued")

    def test_the_drain_does_not_replan_a_goal_whose_work_is_parked(self):
        """Planning it again would duplicate the file that already finished. Parked work resumes task by task."""
        gid = db.create_goal("اكتب نصائح في ملف Word")
        done = db.create_task(gid, "Draft", "write", self.gm["id"], self.gm["id"])
        db.update_task(done["id"], "done", "wrote it")
        parked = db.create_task(gid, "Review", "review", self.gm["id"], self.gm["id"])
        db.update_task(parked["id"], "waiting", "provider unavailable")
        db.update_goal(gid, "queued", "waiting on the provider")
        started = []
        self.assertEqual(server.drain_queue(start=lambda g, t: started.append(g)), [])
        self.assertEqual(started, [])

    def test_a_queued_goal_with_no_work_yet_still_names_its_time(self):
        gid = db.create_goal("اكتب 3 نصائح")
        orchestrator.plan_failed(gid, self.gm, "503 overloaded", "اكتب 3 نصائح")
        g = server.goal_view(db.get_goal(gid))
        self.assertEqual(g["status"], "queued")
        self.assertIn("الطابور", g["report"])
        self.assertIn("resume_at", g)


class AWordFileCarriesTheWordsNotTheMarkdown(unittest.TestCase):
    def test_bold_marks_become_bold_and_disappear(self):
        body = artefacts.docx_bytes("# نصائح\n**التاريخ:** 2026-12-19\nنص عادي.")
        text, why = artefacts.text_of("tips.docx", body)
        self.assertIsNone(why)
        self.assertNotIn("**", text)
        self.assertIn("التاريخ: 2026-12-19", text)
        self.assertIn("<w:b/>", __import__("zipfile").ZipFile(__import__("io").BytesIO(body)).read("word/document.xml").decode())

    def test_a_link_is_written_out_and_a_rule_is_dropped(self):
        text, why = artefacts.text_of("x.docx", artefacts.docx_bytes("اقرأ [الدليل](https://example.com/a)\n---\nآخر سطر"))
        self.assertIsNone(why)
        self.assertIn("الدليل (https://example.com/a)", text)
        self.assertNotIn("---", text)
        self.assertNotIn("](", text)
        self.assertIn("آخر سطر", text)

class AShortRefusalIsAShortWait(unittest.TestCase):
    """A per-minute limit is not a daily one.

    groq's own words on 19 Dec: "Limit 8000, Used 7445, Requested 3434. Please try again in 21.5925s". The task was
    parked until midnight - a whole day for a twenty-second wait - and a three-task goal that could have finished in
    a minute was told it would come back tomorrow.
    """

    def test_a_tokens_per_minute_refusal_comes_back_in_a_minute_not_a_day(self):
        now = time.time()
        groq = ('HTTP 429 rate limited by groq: {"error":{"message":"Rate limit reached for model `openai/gpt-oss-120b`'
                ' on tokens per minute (TPM): Limit 8000, Used 7445, Requested 3434. Please try again in 21.5925s."}}')
        at = orchestrator._resume_at(now, groq)
        self.assertGreaterEqual(at, now + 45)
        self.assertLessEqual(at, now + 600)

    def test_a_daily_refusal_still_waits_for_the_reset(self):
        now = time.time()
        at = orchestrator._resume_at(now, "HTTP 429 rate limited (per day)")
        self.assertGreater(at, now + 3600)

    def test_an_unreadable_refusal_falls_back_to_the_next_reset(self):
        now = time.time()
        self.assertGreater(orchestrator._resume_at(now, ""), now + 3600)
    def test_the_refusal_detail_is_read_from_the_router_not_from_the_generic_error(self):
        """The raised error says only that everyone refused; the per-minute number lives in the router's log."""
        from office import llm
        llm.LAST_ERRORS.append({"ts": int(time.time()), "failures": [
            "openrouter: closed for today (provider 402)",
            "groq: HTTP 429 rate limited: tokens per minute (TPM): Limit 8000, Used 7445, Requested 3434. "
            "Please try again in 21.5925s"]})
        try:
            now = time.time()
            at = orchestrator._resume_at(now, orchestrator._last_refusals())
            self.assertLess(at, now + 600)          # a minute, not midnight
            self.assertGreater(at, now)
        finally:
            llm.LAST_ERRORS.pop()
