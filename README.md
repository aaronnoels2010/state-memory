# state-memory

A **durable, structured task & state tracker for AI agents**. It gives an agent
a place to write down what it's doing — an ordered todo list with statuses and
an append-only decision log — and read it back later. State **survives context
compaction and session restarts**, so a long task can resume cleanly instead of
losing the thread.

This is the deliberate opposite of a *semantic memory* service:

| | semantic memory | **state-memory** |
|---|---|---|
| Read model | fuzzy, ranked by similarity (top-N) | **exact, complete, ordered** |
| Core unit | a remembered fact | **a task with a status** + a log entry |
| Duplicates | deduped / rejected | **kept** (the log is an audit trail) |
| Resume | "probably relevant" | **deterministic snapshot** |

If you want "what does the user like?" use a semantic memory tool. If you want
"what am I in the middle of, and why did I decide it this way?" use this.

---

## How it works

```
  MCP client (Claude Code)                 optional HTTP client (LangGraph, scripts)
            │                                          │
            ▼                                          ▼
   mcp_server/server.py  ───imports───►  app/store.py  ◄───  app/main.py (FastAPI)
                                              │
                                        ┌─────▼─────┐
                                        │  SQLite   │  tasks + log  (source of truth)
                                        └───────────┘
```

The MCP server talks to **SQLite directly** — there is no service to keep
running and nothing to fail-to-connect to. `app/main.py` is an *optional* HTTP
layer for non-MCP clients; you don't need it for Claude Code.

- **`tasks`** — ordered, status-bearing work items (`todo → doing → done`, plus
  `blocked` / `cancelled`), with optional `detail` and subtasks via `parent_id`.
- **`log`** — append-only entries (`decision` / `note` / `blocker` / `result`).
  Never edited, never deduped.
- **`scope`** — the stable key that groups one piece of work (a feature or
  ticket name). It is **not** a conversation id; that's the whole point — scope
  is how state is found again in a later session.

### Folder structure

```
state-memory/
├── app/
│   ├── config.py     # STATE_DB_PATH / STATE_SCOPE
│   ├── models.py     # pydantic schemas + status/kind enums
│   ├── store.py      # SQLite tasks + log — the core (stdlib + pydantic only)
│   └── main.py       # OPTIONAL FastAPI HTTP layer
├── mcp_server/
│   ├── server.py     # MCP stdio server (imports app/store.py directly)
│   └── requirements.txt
├── tests/
│   └── test_store.py
├── requirements.txt
├── .env.example
└── pytest.ini
```

---

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # tweak STATE_DB_PATH if you like
pytest                        # 16 tests, no network
```

By default the tracker lives at `./data/state.db`. Set an absolute
`STATE_DB_PATH` to share one tracker across every project.

### Optional HTTP API

```bash
uvicorn app.main:app --reload --port 8001   # docs at http://localhost:8001/docs
```

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health` | liveness + known scopes |
| POST | `/tasks` | add a task |
| GET | `/tasks?scope=&status=` | list tasks (exact, ordered) |
| PATCH | `/tasks/{id}/status` | change status |
| PATCH | `/tasks/{id}` | edit title/detail |
| DELETE | `/tasks/{id}` | delete a task |
| POST | `/log` | append a log entry |
| GET | `/log?scope=&kind=&limit=` | read the log |
| GET | `/snapshot?scope=` | the resume primitive |

---

## MCP server (Claude Code)

The MCP SDK pins a newer Starlette than FastAPI allows, so the server gets its
own virtualenv:

```bash
python -m venv mcp_server/.venv
mcp_server/.venv/bin/pip install -r mcp_server/requirements.txt
```

### Tools

| Tool | Purpose |
|------|---------|
| `task_add(title, scope?, detail?, parent_id?)` | add a task (starts `todo`) |
| `task_set_status(task_id, status)` | `todo`/`doing`/`blocked`/`done`/`cancelled` |
| `task_update(task_id, title?, detail?)` | edit title/detail |
| `task_list(scope?, status?)` | complete, ordered list |
| `log_decision(body, scope?, kind?, task_id?)` | append to the immutable log |
| `state_snapshot(scope?)` | **resume**: open tasks + recent decisions |
| `state_scopes()` | list all scopes with saved state |

The intended loop: `state_snapshot` first (rehydrate) → work, flipping task
status and logging decisions as you go → next session, `state_snapshot` again.

### Add it to Claude Code

No service needs to be running — just point it at a DB file:

```bash
claude mcp add state-memory \
  -s user \
  -e STATE_DB_PATH=/Users/aaron.noels/.state-memory/state.db \
  -- /Users/aaron.noels/DEV/state-memory/mcp_server/.venv/bin/python \
     /Users/aaron.noels/DEV/state-memory/mcp_server/server.py
```

```bash
claude mcp get state-memory   # Scope: User config; Status: Connected
```

The tools appear as `mcp__state-memory__task_add`,
`mcp__state-memory__state_snapshot`, and so on. Run `/mcp` in a session to
confirm it's connected.

---

## Extending

The layering is intentional:

- **Auth / multi-user**: add an API-key dependency in `app/main.py`; add a
  `user` column alongside `scope`.
- **Scale storage**: swap SQLite for Postgres behind the same `StateStore`
  interface — the MCP tools don't change.
- **Auto-scope**: derive `scope` from the git root or cwd instead of passing it.
- **Pruning**: archive `done`/`cancelled` tasks past a cutoff to keep snapshots
  tight.
