"""Optional FastAPI HTTP layer over the StateStore.

You do NOT need this to use the MCP server (that talks to the store directly).
It exists for non-MCP clients — LangGraph tools, scripts, dashboards.

    uvicorn app.main:app --reload --port 8001
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException

from .config import db_path
from .models import (
    AddTaskRequest,
    LogEntry,
    LogRequest,
    SetStatusRequest,
    Snapshot,
    Task,
    UpdateTaskRequest,
)
from .store import StateStore

app = FastAPI(title="state-memory", version="0.1.0")
_store = StateStore(db_path())


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "scopes": _store.list_scopes()}


@app.post("/tasks", response_model=Task)
def add_task(req: AddTaskRequest) -> Task:
    try:
        return _store.add_task(
            scope=req.scope, title=req.title, detail=req.detail, parent_id=req.parent_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/tasks", response_model=list[Task])
def list_tasks(scope: str, status: str | None = None) -> list[Task]:
    return _store.list_tasks(scope, status=status)  # type: ignore[arg-type]


@app.patch("/tasks/{task_id}/status", response_model=Task)
def set_status(task_id: str, req: SetStatusRequest) -> Task:
    try:
        task = _store.set_status(task_id, req.status)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if task is None:
        raise HTTPException(status_code=404, detail=f"no task {task_id}")
    return task


@app.patch("/tasks/{task_id}", response_model=Task)
def update_task(task_id: str, req: UpdateTaskRequest) -> Task:
    task = _store.update_task(task_id, title=req.title, detail=req.detail)
    if task is None:
        raise HTTPException(status_code=404, detail=f"no task {task_id}")
    return task


@app.delete("/tasks/{task_id}")
def delete_task(task_id: str) -> dict:
    return {"deleted": _store.delete_task(task_id), "id": task_id}


@app.post("/log", response_model=LogEntry)
def log_event(req: LogRequest) -> LogEntry:
    try:
        return _store.log_event(scope=req.scope, body=req.body, kind=req.kind, task_id=req.task_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/log", response_model=list[LogEntry])
def list_log(scope: str, kind: str | None = None, limit: int | None = None) -> list[LogEntry]:
    return _store.list_log(scope, kind=kind, limit=limit)  # type: ignore[arg-type]


@app.get("/snapshot", response_model=Snapshot)
def snapshot(scope: str) -> Snapshot:
    return _store.snapshot(scope)
