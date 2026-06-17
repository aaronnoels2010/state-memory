"""The core: a SQLite-backed task tracker + append-only decision log.

Deliberately dependency-light (stdlib sqlite3 + pydantic only) so the MCP
server can import it directly — no HTTP service, no embedding model, nothing to
keep running. This file is the source of truth; everything else wraps it.

Two concepts:
  * tasks  — ordered, status-bearing work items (mutable: status/title/detail)
  * log    — append-only decisions/notes/blockers/results (never updated)

Reads are exact and complete (not ranked/fuzzy) — the whole point of a tracker.
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .models import OPEN_STATUSES, LogEntry, LogKind, Snapshot, Task, TaskStatus

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id         TEXT PRIMARY KEY,
    scope      TEXT NOT NULL,
    title      TEXT NOT NULL,
    status     TEXT NOT NULL,
    detail     TEXT,
    parent_id  TEXT,
    order_idx  INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_scope  ON tasks(scope);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);

CREATE TABLE IF NOT EXISTS log (
    id         TEXT PRIMARY KEY,
    scope      TEXT NOT NULL,
    kind       TEXT NOT NULL,
    body       TEXT NOT NULL,
    task_id    TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log_scope ON log(scope);
"""

VALID_STATUSES: set[str] = {"todo", "doing", "blocked", "done", "cancelled"}
VALID_KINDS: set[str] = {"decision", "note", "blocker", "result"}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _new_id() -> str:
    return uuid.uuid4().hex


class StateStore:
    def __init__(self, db_path: Path):
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # --- row -> model --------------------------------------------------------
    @staticmethod
    def _to_task(row: sqlite3.Row) -> Task:
        return Task(
            id=row["id"],
            scope=row["scope"],
            title=row["title"],
            status=row["status"],
            detail=row["detail"],
            parent_id=row["parent_id"],
            order_idx=row["order_idx"],
            created_at=_dt(row["created_at"]),
            updated_at=_dt(row["updated_at"]),
        )

    @staticmethod
    def _to_log(row: sqlite3.Row) -> LogEntry:
        return LogEntry(
            id=row["id"],
            scope=row["scope"],
            kind=row["kind"],
            body=row["body"],
            task_id=row["task_id"],
            created_at=_dt(row["created_at"]),
        )

    # --- tasks ---------------------------------------------------------------
    def add_task(
        self,
        *,
        scope: str,
        title: str,
        detail: str | None = None,
        parent_id: str | None = None,
    ) -> Task:
        if parent_id is not None and self.get_task(parent_id) is None:
            raise ValueError(f"parent_id {parent_id!r} does not exist")
        row = self._conn.execute(
            "SELECT COALESCE(MAX(order_idx), 0) AS m FROM tasks WHERE scope = ?", (scope,)
        ).fetchone()
        order_idx = row["m"] + 1
        now = _utcnow()
        task_id = _new_id()
        self._conn.execute(
            """INSERT INTO tasks
               (id, scope, title, status, detail, parent_id, order_idx, created_at, updated_at)
               VALUES (?, ?, ?, 'todo', ?, ?, ?, ?, ?)""",
            (task_id, scope, title, detail, parent_id, order_idx, now, now),
        )
        self._conn.commit()
        return self.get_task(task_id)  # type: ignore[return-value]

    def get_task(self, task_id: str) -> Task | None:
        row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._to_task(row) if row else None

    def set_status(self, task_id: str, status: TaskStatus) -> Task | None:
        if status not in VALID_STATUSES:
            raise ValueError(f"invalid status {status!r}; expected one of {sorted(VALID_STATUSES)}")
        if self.get_task(task_id) is None:
            return None
        self._conn.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
            (status, _utcnow(), task_id),
        )
        self._conn.commit()
        return self.get_task(task_id)

    def update_task(
        self, task_id: str, *, title: str | None = None, detail: str | None = None
    ) -> Task | None:
        if self.get_task(task_id) is None:
            return None
        sets, values = [], []
        if title is not None:
            sets.append("title = ?")
            values.append(title)
        if detail is not None:
            sets.append("detail = ?")
            values.append(detail)
        if not sets:
            return self.get_task(task_id)
        sets.append("updated_at = ?")
        values.append(_utcnow())
        values.append(task_id)
        self._conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", values)
        self._conn.commit()
        return self.get_task(task_id)

    def list_tasks(self, scope: str, *, status: TaskStatus | None = None) -> list[Task]:
        query = "SELECT * FROM tasks WHERE scope = ?"
        params: list[str] = [scope]
        if status is not None:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY order_idx ASC"
        return [self._to_task(r) for r in self._conn.execute(query, params).fetchall()]

    def delete_task(self, task_id: str) -> bool:
        cur = self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        self._conn.commit()
        return cur.rowcount > 0

    # --- log (append-only) ---------------------------------------------------
    def log_event(
        self, *, scope: str, body: str, kind: LogKind = "note", task_id: str | None = None
    ) -> LogEntry:
        if kind not in VALID_KINDS:
            raise ValueError(f"invalid kind {kind!r}; expected one of {sorted(VALID_KINDS)}")
        now = _utcnow()
        log_id = _new_id()
        self._conn.execute(
            "INSERT INTO log (id, scope, kind, body, task_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (log_id, scope, kind, body, task_id, now),
        )
        self._conn.commit()
        row = self._conn.execute("SELECT * FROM log WHERE id = ?", (log_id,)).fetchone()
        return self._to_log(row)

    def list_log(
        self, scope: str, *, kind: LogKind | None = None, limit: int | None = None
    ) -> list[LogEntry]:
        query = "SELECT * FROM log WHERE scope = ?"
        params: list[str] = [scope]
        if kind is not None:
            query += " AND kind = ?"
            params.append(kind)
        query += " ORDER BY created_at ASC, rowid ASC"
        entries = [self._to_log(r) for r in self._conn.execute(query, params).fetchall()]
        if limit is not None and limit > 0:
            return entries[-limit:]
        return entries

    # --- the resume primitive ------------------------------------------------
    def snapshot(self, scope: str, *, recent_log: int = 15) -> Snapshot:
        open_tasks = [t for t in self.list_tasks(scope) if t.status in OPEN_STATUSES]
        done_count = len(self.list_tasks(scope, status="done"))
        return Snapshot(
            scope=scope,
            open_tasks=open_tasks,
            done_count=done_count,
            recent_log=self.list_log(scope, limit=recent_log),
        )

    def list_scopes(self) -> list[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT scope FROM tasks UNION SELECT DISTINCT scope FROM log ORDER BY scope"
        ).fetchall()
        return [r[0] for r in rows]

    def close(self) -> None:
        self._conn.close()
