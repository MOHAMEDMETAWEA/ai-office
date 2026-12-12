"""The office answers in the language of the goal.

The report headings and the task titles are prompt-level, so what a test can prove is that the
instruction is present in the files the General Manager actually loads. The proof that the model
obeys it is a live run in Egyptian Arabic, reported with its verbatim output.
"""
from pathlib import Path

from office import seed

ROOT = Path(__file__).resolve().parents[1]


def test_briefing_skill_switches_headings_and_names_to_the_goal_language():
    text = (ROOT / "skills" / "executive-briefing" / "SKILL.md").read_text(encoding="utf-8")
    assert "language of the goal" in text
    for heading in ("الحكم", "النتائج", "قرارات مطلوبة", "الخطوة التالية المقترحة"):
        assert heading in text, heading
    assert "كريم" in text            # names take the goal's script
    assert "Decisions needed" in text  # the section itself survives every language


def test_general_manager_job_description_asks_for_goal_language_task_titles():
    jd = next(jd for name, role, tools, sk, jd in seed.ROSTER if role == "General Manager")
    assert "language of the goal" in jd
