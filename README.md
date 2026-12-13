# taskline

Three parts that fit together: a **queue** that keeps user tasks ("runs") in a SQLite file and
lends them to workers, an **agent loop** that runs one task with a model function and tools, and
a **worker** that claims a run, runs the agent on it and saves the outcome.
Python 3.11+, standard library only (`pytest` for tests).

```
python -m pytest
```
```python
queue = Queue("taskline.db")
queue.submit({"run_id": "r1", "user_id": 1, "task": "find the last bus"})
work_one(queue, model, tools)     # claim one run, run the agent, save the outcome
```

## Modules

`queue.py` + `validation.py`: the queue. `agent.py`: the loop. `pipeline.py`: what happens to each
model reply. `replies.py`, `arguments.py`, `approval.py`, `execution.py`, `redaction.py`,
`context.py`, `messages.py`: one small job each. `worker.py`: `work_one`.

## Key decisions

- **SQLite: default rollback journal, one write lock per call.** Every public method is one
  transaction opened with `BEGIN IMMEDIATE`, which takes the write lock before reading, so two
  workers can never both see a run as free. A call that finds the file locked waits up to a
  30 s busy timeout. I tried WAL and removed it: every call writes, so it gained nothing, and
  it gave "database is locked" when many processes created a new file at once.
- **Lease expiry is lazy.** There is no background thread. Each transaction first requeues runs
  whose lease has lapsed (`now >= expiry`) and drops lapsed tombstones, so `get` and `stats` are
  right without anyone calling `claim`. A lease is a random token plus an expiry; `heartbeat`
  resets the expiry to `now + lease_seconds`, and expiry, `stop`, `complete` and `fail` clear the
  token. A lost lease returns `False` (a normal event), it does not raise.
- **Retries keep their place in line.** Claim order is priority, then original submit order, so
  a retried run (after its 2 s, 4 s backoff) is ahead of newer runs of the same priority. A run
  is `dead` once its attempts are used up.
- **Strict input.** Numbers must be real `int`s (`True`, `1.0`, `"1"` are refused), patterns use
  `fullmatch`, `user_id` is stored as text (any size of integer is valid), and every query binds
  its values with `?`, so SQL in a field is only data.
- **Approval fails closed.** A gated tool gets a question with a fresh `uuid4` id. Only exactly
  `{"input_id": <that id>, "decision": "approve"}` is a yes; anything else, including `approve`
  raising or being absent, is a no. A no is remembered, so repeating the call ends the run
  `declined` without asking twice. The tool runs with the args the model sent.
- **Repeats.** The same call (tool and args, key order ignored) a 3rd time in a row is blocked;
  a 4th ends the run `failed`/`loop`. A call with invalid arguments neither counts as a repeat nor
  interrupts a streak, since it never became a real call. Every tool call, even a refused one,
  is a numbered step, because final answers cite step numbers as evidence.
- **Secrets.** A `secret_params` value reaches only the tool: it shows as `[redacted]` in steps
  and in the approval question, and is scrubbed from error text that quotes it (also in its
  `repr` and JSON-escaped spellings). The package never prints or logs.
- **Worker.** Its heartbeat is the agent's `should_stop`, so it runs before every model call.
  If it fails (run stopped or lease lost) the agent stops and nothing is reported. Any finished
  outcome is saved with `complete`; only an exception from the model becomes a retryable
  `fail` (error = class name).

## Limits and next steps

`budget` is stored but never enforced. Heartbeats only happen between model calls, so a long tool
call or a slow approval can outlive the lease (the late `complete` is refused, but what the tool
already did stays done). SQLite has one writer at a time. A tool that returns a secret in a
successful result is not scrubbed. Next: a background heartbeat, enforcing `budget`, a polling
worker loop, and Postgres (`SKIP LOCKED`) beyond a few dozen workers.
