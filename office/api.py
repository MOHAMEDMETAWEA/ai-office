"""Run: uvicorn office.api:app --reload   (REST only in M1; WebSocket events arrive in M4)"""
import threading
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from . import db, orchestrator, seed
from .llm import get_llm

app = FastAPI(title="AI Office")
seed.seed()

class GoalIn(BaseModel):
    text: str = Field(min_length=3, max_length=2000)

@app.post("/goals", status_code=202)
def create_goal(body: GoalIn):
    gid = db.create_goal(body.text)
    threading.Thread(target=orchestrator.run_goal, args=(body.text, get_llm(), gid), daemon=True).start()
    return {"goal_id": gid}

@app.get("/goals/{gid}")
def goal(gid: str):
    g = db.get_goal(gid)
    if not g: raise HTTPException(404, "goal not found")
    return {**g, "tasks": db.list_tasks(gid), "usage": db.usage_summary(gid)}

@app.get("/employees")
def employees(): return db.list_employees()

@app.get("/tasks")
def tasks(goal_id: str | None = None): return db.list_tasks(goal_id)
