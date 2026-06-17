"""Pydantic schemas + the small set of enums that define valid state."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# A task moves through these. `done`/`cancelled` are terminal.
TaskStatus = Literal["todo", "doing", "blocked", "done", "cancelled"]
OPEN_STATUSES: tuple[TaskStatus, ...] = ("todo", "doing", "blocked")

# Append-only log entries are typed so a snapshot can foreground decisions.
LogKind = Literal["decision", "note", "blocker", "result"]

MAX_TITLE = 500
MAX_BODY = 10_000
MAX_SCOPE = 200


def _clean(value: str, *, field: str, max_len: int) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{field} must not be blank")
    if len(value) > max_len:
        raise ValueError(f"{field} exceeds {max_len} chars")
    return value


class Task(BaseModel):
    id: str
    scope: str
    title: str
    status: TaskStatus
    detail: str | None = None
    parent_id: str | None = None
    order_idx: int
    created_at: datetime
    updated_at: datetime


class LogEntry(BaseModel):
    id: str
    scope: str
    kind: LogKind
    body: str
    task_id: str | None = None
    created_at: datetime


class Snapshot(BaseModel):
    """Everything needed to rehydrate a piece of work after compaction."""

    scope: str
    open_tasks: list[Task]
    done_count: int
    recent_log: list[LogEntry]


# --- request bodies (used by the optional HTTP layer) -----------------------
class AddTaskRequest(BaseModel):
    scope: str = Field(..., max_length=MAX_SCOPE)
    title: str = Field(..., max_length=MAX_TITLE)
    detail: str | None = Field(None, max_length=MAX_BODY)
    parent_id: str | None = None

    @field_validator("scope")
    @classmethod
    def _scope(cls, v: str) -> str:
        return _clean(v, field="scope", max_len=MAX_SCOPE)

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        return _clean(v, field="title", max_len=MAX_TITLE)


class SetStatusRequest(BaseModel):
    status: TaskStatus


class UpdateTaskRequest(BaseModel):
    title: str | None = Field(None, max_length=MAX_TITLE)
    detail: str | None = Field(None, max_length=MAX_BODY)


class LogRequest(BaseModel):
    scope: str = Field(..., max_length=MAX_SCOPE)
    body: str = Field(..., max_length=MAX_BODY)
    kind: LogKind = "note"
    task_id: str | None = None

    @field_validator("scope")
    @classmethod
    def _scope(cls, v: str) -> str:
        return _clean(v, field="scope", max_len=MAX_SCOPE)

    @field_validator("body")
    @classmethod
    def _body(cls, v: str) -> str:
        return _clean(v, field="body", max_len=MAX_BODY)
