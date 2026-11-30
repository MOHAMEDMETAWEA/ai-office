"""Moderated multi-agent meeting: each participant speaks per round, the GM summarises and files action items as tasks."""
from . import db, events
from .agents import run_agent
from .orchestrator import execute_goal

def run_meeting(topic, participant_ids, llm, rounds=2, execute=True, meeting_id=None):
    try:
        return _run_meeting(topic, participant_ids, llm, rounds, execute, meeting_id)
    except Exception as e:
        # Never leave a meeting stuck on "running" (e.g. free-tier rate limit hit mid-meeting).
        if meeting_id:
            db.update("meetings", meeting_id, summary=f"Meeting failed: {e}", status="failed")
            events.emit("meeting_ended", meeting_id=meeting_id, summary=f"Meeting failed: {e}")
        raise

def _run_meeting(topic, participant_ids, llm, rounds, execute, meeting_id):
    gm = db.employee_by_role("General Manager")
    people = [db.get_employee(i) for i in participant_ids]
    people = [p for p in people if p]
    if gm and gm["id"] not in [p["id"] for p in people]: people.insert(0, gm)
    if len(people) < 2: raise ValueError("a meeting needs at least 2 participants")
    mid = meeting_id or db.create_meeting(topic, [p["id"] for p in people])
    gid = db.create_goal(f"Meeting: {topic}", "in_progress"); db.update("meetings", mid, goal_id=gid)
    events.emit("meeting_started", meeting_id=mid, topic=topic, participants=[p["id"] for p in people])
    transcript = []
    for rnd in range(1, rounds + 1):
        for p in people:
            ctx = "\n".join(f"{t['name']} ({t['role']}): {t['text']}" for t in transcript) or "(no one has spoken yet)"
            res = run_agent({**p, "tools": []}, f"MEETING: Topic: {topic}\nRound {rnd}/{rounds}. Transcript so far:\n{ctx}\n\n"
                            "Give your contribution from your role's point of view in at most 80 words.", llm, gid, announce=False)
            line = {"agent_id": p["id"], "name": p["name"], "role": p["role"], "text": res.text[:600], "failed": res.status != "ok"}
            transcript.append(line)
            db.update("meetings", mid, transcript=transcript)
            events.emit("message", meeting_id=mid, agent_id=p["id"], name=p["name"], text=line["text"], kind="meeting")
    if transcript and all(t.get("failed") for t in transcript): raise RuntimeError("every participant turn failed (see run errors; often the API rate limit)")
    full = "\n".join(f"{t['name']} ({t['role']}): {t['text']}" for t in transcript)
    s = run_agent(gm, f"MEETING_SUMMARY: Topic: {topic}\nTranscript:\n{full}\n\nSummarise decisions in 3 lines and create one task per concrete action item "
                  "with the create_task tool.", llm, gid)
    db.update("meetings", mid, summary=s.text, status="done")
    events.emit("meeting_ended", meeting_id=mid, summary=s.text)
    if execute and db.list_tasks(gid): execute_goal(gid, llm)
    elif not db.list_tasks(gid): db.update_goal(gid, "done", s.text)
    return db.get_meeting(mid)
