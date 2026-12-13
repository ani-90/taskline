# taskline

A **queue** that keeps user tasks ("runs") in a SQLite file and lends them to workers, an **agent
loop** that runs one task with a model function and tools, and a **worker** that claims a run,
runs the agent on it and saves the result. Python 3.11+, standard library only.

```
python -m pytest
```
```python
queue = Queue("taskline.db")
queue.submit({"run_id": "r1", "user_id": 1, "task": "find the last bus"})
work_one(queue, model, tools)      # claim one run, run the agent, save the outcome
```

Files: `queue.py`, `validation.py` · `agent.py` (the loop), `pipeline.py` (what happens to each
reply), small helpers for replies, arguments, approval, redaction, context, messages · `worker.py`.

## Queue

- **One write lock per call.** Every method is a single transaction opened with `BEGIN IMMEDIATE`.
  *Why:* two workers calling `claim` together, or two `submit`s of one `run_id`, can never both
  see "free" and both act. *Cost:* writes take turns. I tried WAL and removed it: every call
  writes so it gained nothing, and it gave "database is locked" when many processes opened a new
  file at once.
- **Expiry is applied lazily, no background thread.** Each transaction first requeues runs whose
  lease has lapsed and deletes tombstones that have lapsed. *Why:* `get` and `stats` are right
  without anyone calling `claim`, it survives crashes and restarts (only stored times are
  compared), and there is nothing to race or fake.
- **Lease = random token + expiry.** A lease is over when `now >= expiry`. `heartbeat` resets the
  expiry to `now + lease_seconds` (it does not add). Expiry, `stop`, `complete` and `fail` clear
  the token. *Why:* a frozen worker that wakes up cannot overwrite the worker that took over.
- **Losing a lease returns `False`, it does not raise.** It is a normal event the caller branches
  on. Bad input (a result JSON cannot hold, a non-string error) does raise `ValidationError` and
  the run keeps its lease.
- **Retries.** `attempts` counts claims. Lapsed lease with attempts left → queued; none left →
  `dead`, error `lease_expired`. Retryable `fail` → queued but unclaimable until
  `now + base * 2^(attempts-1)`. *Why:* a failing dependency is not hammered and a run that
  always kills its worker cannot loop forever. A retried run keeps its place in line (priority,
  then original submit order) and keeps its error until `complete` clears it.
- **Per-user limit** is counted inside `claim`'s own query, so a user over the limit is skipped
  and the next eligible run is returned.
- **A `stop` for a run that doesn't exist yet becomes a 60 s tombstone.** A later `submit` of that
  id is stored as `stopped` (0 attempts), never claimed, and uses the tombstone up. A second
  `stop` for the same unknown id restarts the 60 s. *Why:* a cancel can arrive before the run it
  cancels; otherwise the run would start anyway.
- **Strict requests.** Equality is checked after defaults are filled in. Numbers must be real
  `int`s (`True`, `1.0`, `"1"` refused). Patterns use `fullmatch` (`$` also matches before a
  trailing newline). `user_id` is stored as text because any positive integer is valid and SQLite
  integers stop at 64 bits. Values are always bound with `?`, so `'; DROP TABLE runs; --` is only data.

## Agent

Each model reply goes through fixed checks, first match wins: not a valid reply → unknown tool →
wrong arguments → repeated call → declined earlier → not approved → tool failed → ok.

- **Steps.** Every tool call is a step, even a refused one; a malformed reply is not. *Why:* a
  final answer's evidence points at step numbers, so a refused call must still take one.
- **Repeats.** The same call (same tool, equal args, key order ignored) a 3rd time in a row is
  blocked and the model is told; the 4th ends the run `failed`/`loop`. A call with wrong arguments
  neither counts as a repeat nor interrupts a streak, since it never became a real call.
- **Approval fails closed.** A gated tool gets `{input_id, tool, args}` with a fresh `uuid4`.
  Only exactly `{"input_id": <that id>, "decision": "approve"}` is a yes; anything else (decline,
  wrong id, missing or extra key, non-dict, `approve` raising, no `approve`) is a no. A no is
  remembered, so asking for the same call again ends the run as `declined` without asking twice.
  One yes covers one execution. Calls with bad arguments are never shown to the user.
- **Tool errors.** `Transient` is retried at once, up to `transient_retries` times, without asking
  the model; any other exception, or a result JSON can't hold, becomes `tool_error: Class: text`
  and the run continues, even if the exception's own `__str__` fails.
- **Verified answers.** Evidence must be non-empty and every number a real step that succeeded.
  Negative or out-of-range numbers never count (a bare list lookup would accept `-1`).
- **Context.** Over `max_context_chars`, the oldest tool messages become `[trimmed]` one by one
  until it fits; the newest tool message and all other messages are untouched and none removed.
  The model receives its own copy of the messages.
- **Secrets.** A `secret_params` value reaches only the tool: it shows as `[redacted]` in steps
  and in the approval question, and is scrubbed from error text that quotes it. Nothing is printed
  or logged. *Not covered:* a tool returning a secret in a successful result, and the model's own
  message, which is kept exactly as sent.

## Worker

The heartbeat is the agent's `should_stop`, so it runs before every model call: it extends the
lease and discovers a stop or a takeover, in which case the agent stops and **reports nothing**.
Any finished outcome (`completed`, `unverified`, `failed`, `declined`, `partial`) is saved with
`complete`: the *work* is done and the outcome says how it went. Only an exception from the
**model** becomes a retryable `fail` (error = class name); tool errors stay inside the agent. An
outcome JSON can't hold fails the run for good, since a retry would give the same one.

## Limits and next steps

- `budget` is stored and passed to the worker but never enforced by the agent.
- Heartbeats only happen between model calls, so a long tool call or slow human approval can
  outlast the lease; the late `complete` is refused but the tool's side effects stay.
- SQLite has one writer at a time; very many workers would queue on it.
- The system message can pass 2,000 characters if the tool names alone do.
- Next: background heartbeat for long tools, enforce `budget`, a polling worker loop with
  monitoring of `dead` runs, and Postgres (`SKIP LOCKED`) beyond a few dozen workers.
