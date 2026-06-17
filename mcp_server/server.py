"""MCP server for state-memory: a durable, structured task/state tracker.

Unlike a semantic-memory server, this one talks to SQLite DIRECTLY — there is
no HTTP service to keep running and nothing to fail-to-connect to. Point it at a
DB file with STATE_DB_PATH and (optionally) a default scope with STATE_SCOPE.

Run directly for stdio transport:
    python mcp_server/server.py

The tools let an agent persist its working state so a long task survives context
compaction and can resume cleanly: enumerate tasks, flip their status, append
decisions to an immutable log, and pull one compact snapshot to rehydrate.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from mcp.server.fastmcp import FastMCP

# Allow `python mcp_server/server.py` to find the sibling `app` package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import db_path, default_scope  # noqa: E402
from app.models import LogEntry, Task  # noqa: E402
from app.store import StateStore  # noqa: E402

INSTRUCTIONS = """\
This server is a durable, STRUCTURED task and state tracker — not fuzzy memory.

Use it to make a long task survivable across context compaction and restarts:
  - Break work into tasks (task_add) and flip their status as you go
    (task_set_status): todo -> doing -> done (or blocked / cancelled).
  - Append durable DECISIONS and blockers to an append-only log (log_decision).
    The log is never edited or deduped — it is the audit trail.
  - When resuming (after compaction, or at the start of a session), call
    state_snapshot FIRST to rehydrate: it returns the open tasks and the most
    recent decisions in one compact block.

Always pass a stable `scope` that identifies the piece of work (e.g. a feature
name or ticket id), NOT a conversation id — scope is how state is grouped so it
can be found again later. If omitted, the server's default scope is used.

This is for in-flight work state, not long-term knowledge: store project facts
and preferences in a semantic-memory tool instead.
"""

mcp = FastMCP("state-memory", instructions=INSTRUCTIONS)
_store = StateStore(db_path())


def _scope(scope: str | None) -> str:
    return (scope or "").strip() or default_scope()


def _fmt_task(t: Task) -> str:
    mark = {"todo": "[ ]", "doing": "[~]", "blocked": "[!]", "done": "[x]", "cancelled": "[-]"}
    sub = " (subtask)" if t.parent_id else ""
    detail = f" — {t.detail}" if t.detail else ""
    return f"{mark.get(t.status, '[ ]')} {t.id[:8]} {t.title}{sub}{detail}"


def _fmt_log(e: LogEntry) -> str:
    link = f" ->{e.task_id[:8]}" if e.task_id else ""
    return f"- ({e.kind}{link}) {e.body}"


@mcp.tool()
def task_add(title: str, scope: str | None = None, detail: str | None = None, parent_id: str | None = None) -> str:
    """Add a task (created in status `todo`).

    Args:
        title: Short imperative description of the work item.
        scope: Stable key grouping this work (feature/ticket name). Defaults to the server scope.
        detail: Optional longer notes about the task.
        parent_id: Optional id of a parent task to make this a subtask.
    """
    try:
        task = _store.add_task(scope=_scope(scope), title=title, detail=detail, parent_id=parent_id)
    except ValueError as exc:
        return f"Could not add task: {exc}"
    return f"Added task {task.id} in scope '{task.scope}':\n{_fmt_task(task)}"


@mcp.tool()
def task_set_status(task_id: str, status: str) -> str:
    """Change a task's status.

    Args:
        task_id: Full or returned task id.
        status: One of todo | doing | blocked | done | cancelled.
    """
    try:
        task = _store.set_status(task_id, status)  # type: ignore[arg-type]
    except ValueError as exc:
        return f"Refused: {exc}"
    if task is None:
        return f"No task found with id {task_id}."
    return f"Task {task.id[:8]} is now {task.status}:\n{_fmt_task(task)}"


@mcp.tool()
def task_update(task_id: str, title: str | None = None, detail: str | None = None) -> str:
    """Edit a task's title and/or detail (status is unchanged; use task_set_status for that).

    Args:
        task_id: The task to edit.
        title: New title (omit to leave unchanged).
        detail: New detail (omit to leave unchanged).
    """
    if title is None and detail is None:
        return "Nothing to update: provide title and/or detail."
    task = _store.update_task(task_id, title=title, detail=detail)
    if task is None:
        return f"No task found with id {task_id}."
    return f"Updated task {task.id[:8]}:\n{_fmt_task(task)}"


@mcp.tool()
def task_list(scope: str | None = None, status: str | None = None) -> str:
    """List tasks in a scope, in creation order. Complete and exact (not ranked).

    Args:
        scope: Which work to list. Defaults to the server scope.
        status: Optional filter: todo | doing | blocked | done | cancelled.
    """
    s = _scope(scope)
    tasks = _store.list_tasks(s, status=status)  # type: ignore[arg-type]
    if not tasks:
        return f"No tasks in scope '{s}'" + (f" with status {status}." if status else ".")
    header = f"Tasks in '{s}'" + (f" (status={status})" if status else "") + f" — {len(tasks)}:"
    return header + "\n" + "\n".join(_fmt_task(t) for t in tasks)


@mcp.tool()
def log_decision(body: str, scope: str | None = None, kind: str = "decision", task_id: str | None = None) -> str:
    """Append an entry to the immutable log. Use for decisions, blockers, results, notes.

    Entries are never edited or deduped — this is the durable audit trail that
    explains *why* the work looks the way it does.

    Args:
        body: What was decided / observed (a clear, self-contained statement).
        scope: Which work this belongs to. Defaults to the server scope.
        kind: One of decision | note | blocker | result.
        task_id: Optional task this entry relates to.
    """
    try:
        entry = _store.log_event(scope=_scope(scope), body=body, kind=kind, task_id=task_id)  # type: ignore[arg-type]
    except ValueError as exc:
        return f"Refused: {exc}"
    return f"Logged {entry.kind} in scope '{entry.scope}'."


@mcp.tool()
def state_snapshot(scope: str | None = None) -> str:
    """Rehydrate working state for a scope: open tasks + recent decisions.

    Call this FIRST when resuming a task after compaction or at session start.

    Args:
        scope: Which work to resume. Defaults to the server scope.
    """
    s = _scope(scope)
    snap = _store.snapshot(s)
    if not snap.open_tasks and not snap.recent_log and snap.done_count == 0:
        return f"No saved state for scope '{s}'. Nothing to resume yet."
    lines = [f"State for '{s}' — {len(snap.open_tasks)} open, {snap.done_count} done."]
    if snap.open_tasks:
        lines.append("\nOpen tasks:")
        lines.extend(_fmt_task(t) for t in snap.open_tasks)
    if snap.recent_log:
        lines.append("\nRecent log:")
        lines.extend(_fmt_log(e) for e in snap.recent_log)
    return "\n".join(lines)


@mcp.tool()
def state_scopes() -> str:
    """List all scopes that currently have any saved tasks or log entries."""
    scopes = _store.list_scopes()
    if not scopes:
        return "No scopes yet."
    return "Scopes:\n" + "\n".join(f"- {s}" for s in scopes)


if __name__ == "__main__":
    mcp.run()  # stdio transport by default
