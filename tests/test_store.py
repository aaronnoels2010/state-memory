"""Tests for the StateStore core — the source of truth.

Each test gets a fresh temp DB so there's no shared state and no network.
"""
from __future__ import annotations

import pytest

from app.store import StateStore


@pytest.fixture()
def store(tmp_path):
    s = StateStore(tmp_path / "state.db")
    yield s
    s.close()


def test_add_task_starts_as_todo_and_orders(store):
    a = store.add_task(scope="feat", title="first")
    b = store.add_task(scope="feat", title="second")
    assert a.status == "todo"
    assert a.order_idx < b.order_idx
    listed = store.list_tasks("feat")
    assert [t.title for t in listed] == ["first", "second"]  # creation order, exact


def test_order_idx_is_per_scope(store):
    a = store.add_task(scope="x", title="a")
    b = store.add_task(scope="y", title="b")
    # independent counters, not a global sequence
    assert a.order_idx == 1 and b.order_idx == 1


def test_set_status_and_filter(store):
    t = store.add_task(scope="feat", title="work")
    store.set_status(t.id, "doing")
    store.set_status(t.id, "done")
    assert store.get_task(t.id).status == "done"
    assert store.list_tasks("feat", status="done")[0].id == t.id
    assert store.list_tasks("feat", status="todo") == []


def test_set_status_rejects_invalid(store):
    t = store.add_task(scope="feat", title="work")
    with pytest.raises(ValueError):
        store.set_status(t.id, "wip")


def test_set_status_unknown_task_returns_none(store):
    assert store.set_status("nope", "done") is None


def test_update_task_fields(store):
    t = store.add_task(scope="feat", title="old")
    updated = store.update_task(t.id, title="new", detail="why")
    assert updated.title == "new" and updated.detail == "why"


def test_subtask_requires_existing_parent(store):
    with pytest.raises(ValueError):
        store.add_task(scope="feat", title="child", parent_id="ghost")
    parent = store.add_task(scope="feat", title="parent")
    child = store.add_task(scope="feat", title="child", parent_id=parent.id)
    assert child.parent_id == parent.id


def test_log_is_append_only_and_ordered(store):
    store.log_event(scope="feat", body="chose sqlite", kind="decision")
    store.log_event(scope="feat", body="hit a snag", kind="blocker")
    entries = store.list_log("feat")
    assert [e.body for e in entries] == ["chose sqlite", "hit a snag"]
    assert [e.kind for e in entries] == ["decision", "blocker"]


def test_log_duplicates_are_kept(store):
    # unlike semantic memory, identical decisions are NOT deduped
    store.log_event(scope="feat", body="same", kind="note")
    store.log_event(scope="feat", body="same", kind="note")
    assert len(store.list_log("feat")) == 2


def test_log_limit_returns_most_recent(store):
    for i in range(5):
        store.log_event(scope="feat", body=f"e{i}")
    recent = store.list_log("feat", limit=2)
    assert [e.body for e in recent] == ["e3", "e4"]


def test_log_rejects_invalid_kind(store):
    with pytest.raises(ValueError):
        store.log_event(scope="feat", body="x", kind="rumor")


def test_snapshot_has_open_tasks_done_count_and_recent_log(store):
    t1 = store.add_task(scope="feat", title="open one")
    t2 = store.add_task(scope="feat", title="finished")
    store.set_status(t2.id, "done")
    store.log_event(scope="feat", body="a decision", kind="decision")

    snap = store.snapshot("feat")
    assert snap.scope == "feat"
    assert [t.id for t in snap.open_tasks] == [t1.id]  # done excluded
    assert snap.done_count == 1
    assert snap.recent_log[-1].body == "a decision"


def test_snapshot_scope_isolation(store):
    store.add_task(scope="a", title="task a")
    store.add_task(scope="b", title="task b")
    assert len(store.snapshot("a").open_tasks) == 1
    assert store.snapshot("a").open_tasks[0].title == "task a"


def test_delete_task(store):
    t = store.add_task(scope="feat", title="temp")
    assert store.delete_task(t.id) is True
    assert store.get_task(t.id) is None
    assert store.delete_task(t.id) is False


def test_list_scopes(store):
    store.add_task(scope="alpha", title="x")
    store.log_event(scope="beta", body="y")
    assert store.list_scopes() == ["alpha", "beta"]


def test_persists_across_reopen(tmp_path):
    path = tmp_path / "state.db"
    s1 = StateStore(path)
    t = s1.add_task(scope="feat", title="survives")
    s1.log_event(scope="feat", body="decided", kind="decision")
    s1.close()

    s2 = StateStore(path)  # simulate a new session / process
    assert s2.get_task(t.id).title == "survives"
    assert s2.snapshot("feat").recent_log[0].body == "decided"
    s2.close()
