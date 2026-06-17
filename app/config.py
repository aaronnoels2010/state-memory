"""Env-driven settings. The only real knob is where the SQLite file lives."""
from __future__ import annotations

import os
from pathlib import Path


def db_path() -> Path:
    """Resolve the SQLite path, creating the parent dir if needed.

    Defaults to ./data/state.db so a checkout "just works". Override with
    STATE_DB_PATH (e.g. an absolute path shared across all your projects).
    """
    raw = os.environ.get("STATE_DB_PATH", "data/state.db")
    path = Path(raw).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def default_scope() -> str:
    """Fallback scope when an agent doesn't pass one.

    Scope is the stable key that groups tasks/log for one piece of work so it
    can resume across context compactions *and* across sessions. It is NOT a
    conversation id (those change). Set STATE_SCOPE per project/feature, or pass
    `scope` explicitly on every call.
    """
    return os.environ.get("STATE_SCOPE", "default")
