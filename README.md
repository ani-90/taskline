# taskline

Three parts that fit together: a **queue** that keeps user tasks ("runs") in a SQLite file and
lends them to workers, an **agent loop** that runs one task with a model function and tools, and
a **worker** that claims a run, runs the agent on it and saves the outcome.
Python 3.11+, standard library only (`pytest` for tests).

## How to run

Needs Python 3.11 or newer and `pytest`; nothing else. From the repository root:

```
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install pytest
python -m pytest                # all tests, about 20 seconds
```

`taskline` has nothing to install: run Python from the repository root and `import taskline`
works. To try it, save this as `example.py` in the repository root and run `python example.py`
(it creates `taskline.db` next to it; delete that file to start fresh):

```python
from taskline import Queue, Tool, work_one

def model(messages):                       # any function: messages in, reply out
    if len(messages) == 2:                 # first call: ask for a tool
        return {"tool": "search", "args": {"query": "last bus"}}
    return {"final": {"answer": "22:15", "evidence": [0]}}   # evidence = step numbers

queue = Queue("taskline.db")
queue.submit({"run_id": "r1", "user_id": 1, "task": "find the last bus"})
work_one(queue, model, [Tool("search", lambda query: "22:15", {"query": str})])
print(queue.get("r1")["result"]["status"])  # completed
```

**API** (`queue.py`, `agent.py` + `pipeline.py`, `worker.py`). `Queue(db_path, clock=time.time, *,
lease_seconds=30, max_attempts=3, backoff_base_seconds=2, per_user_limit=2,
tombstone_ttl_seconds=60)`: `submit` (`accepted`, `duplicate`, `refused_stopped`; a different
request under an existing id raises `ConflictError`), `claim`, `heartbeat`, `complete`, `fail`,
`stop`, `get`, `stats`, `close`. `run_agent(model, tools, task, *, config, approve, should_stop)`
returns `{status, reason, answer, steps, model_calls}`. Also `Tool`, `Transient`,
`ValidationError`, `work_one`, and `AgentConfig(max_steps=20, max_invalid_replies=3,
transient_retries=2, max_context_chars=20000)`.

## Key decisions

- **SQLite: default rollback journal, one write lock per call.** Every public method is one
  transaction opened with `BEGIN IMMEDIATE`, which takes the write lock before reading, so two
  workers can never both see a run as free. A locked file is waited on for up to a 30 s
  busy timeout. I tried WAL and removed it: every call writes, so it gained nothing, and it
  gave "database is locked" when many processes created a new file at once.
- **Lease expiry is lazy.** No background thread: each transaction first requeues runs whose
  lease has lapsed (`now >= expiry`) and drops lapsed tombstones, so `get` and `stats` are right
  without anyone calling `claim`. A lease is a random token plus an expiry; `heartbeat` resets
  the expiry to `now + lease_seconds`; expiry, `stop`, `complete` and `fail` clear the token.
  A lost lease returns `False` (a normal event), it does not raise.
- **Retries keep their place in line.** Claim order is priority, then original submit order, so
  a retried run (after its 2 s, 4 s backoff) goes ahead of newer runs of the same priority.
- **Strict input.** Numbers must be real `int`s (`True`, `1.0`, `"1"` are refused); patterns use
  `fullmatch` because `$` also accepts a trailing newline; `user_id` is stored as text (any size
  of integer is valid); queries bind values with `?`, so SQL in a field is only data.
- **Approval fails closed.** A gated tool gets a question with a fresh `uuid4` id. Only exactly
  `{"input_id": <that id>, "decision": "approve"}` is a yes; anything else (including `approve`
  raising or absent) is a no, and a no is remembered: repeating the call ends the run
  `declined` without asking twice. The tool runs with the args the model sent.
- **Replies and steps.** Every tool call, even a refused one, is a numbered step, because a
  final answer cites step numbers as evidence: `completed` if every cited step succeeded,
  otherwise `unverified`. Three invalid replies in a row (not a reply, unknown tool, bad args;
  any valid call resets the count) end the run `failed`/`invalid_replies`. The same call a 3rd
  time in a row is blocked and a 4th ends the run `failed`/`loop`; a call with bad arguments
  neither counts as a repeat nor interrupts a streak, since it never became a real call.
  A tool error reaches the model as `tool_error: ValueError: no such seat`.
- **Secrets.** A `secret_params` value reaches only the tool: `[redacted]` in steps and in the
  approval question, and scrubbed from error text that quotes it (also in `repr` and
  JSON-escaped spellings). The package never prints or logs.
- **Worker.** Its heartbeat is the agent's `should_stop`, so it runs before every model call;
  if it fails (run stopped or lease lost) the agent stops and nothing is reported. Any finished
  outcome is saved with `complete`; only an exception from the model becomes a retryable `fail`.

## Limits and next steps

A run's `budget` is stored and returned by `claim`, but nothing spends or enforces it. Heartbeats
only happen between model calls, so a long tool call or slow approval can outlive the lease (the
late `complete` is refused; what the tool already did stays done). SQLite has one writer at a
time. A secret in a tool's successful result is not scrubbed. The system message drops
parameter details, then shortens its instructions, to stay under 2,000 characters; past about
100 tools even the names would not fit.
Next: a background heartbeat, a polling worker loop, Postgres (`SKIP LOCKED`) for many workers.
