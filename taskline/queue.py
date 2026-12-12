"""A durable run queue on SQLite.

Every public method runs inside one write transaction, so several Queue
objects (threads or processes) can share one file without two of them ever
acting on the same run at the same time.
"""

import json
import sqlite3
import time
from contextlib import contextmanager

from taskline.errors import ConflictError
from taskline.jsonutil import dumps_strict
from taskline.validation import validate_request

STATES = ("queued", "running", "done", "failed", "dead", "stopped")

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS runs (
        seq          INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id       TEXT    NOT NULL UNIQUE,
        user_id      INTEGER NOT NULL,
        task         TEXT    NOT NULL,
        priority     INTEGER NOT NULL,
        budget_json  TEXT,
        state        TEXT    NOT NULL,
        attempts     INTEGER NOT NULL DEFAULT 0,
        lease_token  TEXT,
        lease_expiry REAL,
        not_before   REAL,
        result_json  TEXT,
        error        TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS runs_by_state ON runs (state, priority DESC, seq)",
    """
    CREATE TABLE IF NOT EXISTS tombstones (
        run_id  TEXT PRIMARY KEY,
        created REAL NOT NULL
    )
    """,
)

_BUSY_TIMEOUT_SECONDS = 30


class Queue:
    def __init__(
        self,
        db_path,
        clock=time.time,
        *,
        lease_seconds=30,
        max_attempts=3,
        backoff_base_seconds=2,
        per_user_limit=2,
        tombstone_ttl_seconds=60,
    ):
        self._clock = clock
        self._lease_seconds = lease_seconds
        self._max_attempts = max_attempts
        self._backoff_base_seconds = backoff_base_seconds
        self._per_user_limit = per_user_limit
        self._tombstone_ttl_seconds = tombstone_ttl_seconds
        self._db = self._connect(db_path)
        self._create_schema()

    # -- connection and transactions -------------------------------------

    @staticmethod
    def _connect(db_path):
        # isolation_level=None: sqlite3 starts no transactions on its own;
        # _txn() issues BEGIN and COMMIT explicitly.
        db = sqlite3.connect(db_path, timeout=_BUSY_TIMEOUT_SECONDS, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")  # readers do not block the writer
        return db

    def _create_schema(self):
        with self._txn():
            for statement in _SCHEMA:
                self._db.execute(statement)

    @contextmanager
    def _txn(self):
        """One write transaction: commit if the block ends, roll back if it raises.

        BEGIN IMMEDIATE takes the write lock before the first read, so two
        callers cannot both see "no such run" and then both insert it.
        """
        if self._db is None:
            raise RuntimeError("this Queue is closed")
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None

    # -- submit ----------------------------------------------------------

    def submit(self, request):
        wanted = validate_request(request)  # raises before anything is stored
        with self._txn():
            existing = self._select_run(wanted["run_id"])
            if existing is not None:
                return _answer_for_existing(existing, wanted)
            self._insert_queued(wanted)
        return "accepted"

    def _select_run(self, run_id):
        return self._db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()

    def _insert_queued(self, request):
        budget = request["budget"]
        self._db.execute(
            "INSERT INTO runs (run_id, user_id, task, priority, budget_json, state) "
            "VALUES (?, ?, ?, ?, ?, 'queued')",
            (
                request["run_id"],
                request["user_id"],
                request["task"],
                request["priority"],
                None if budget is None else dumps_strict(budget),
            ),
        )

    # -- read ------------------------------------------------------------

    def get(self, run_id):
        with self._txn():
            row = self._select_run(run_id)
        return None if row is None else _public_run(row)

    def stats(self):
        counts = dict.fromkeys(STATES, 0)
        with self._txn():
            rows = self._db.execute("SELECT state, COUNT(*) AS n FROM runs GROUP BY state")
            for row in rows:
                counts[row["state"]] = row["n"]
        return counts


def _request_of(row):
    """Rebuild the normalised request a stored run was submitted with."""
    budget_json = row["budget_json"]
    return {
        "run_id": row["run_id"],
        "user_id": row["user_id"],
        "task": row["task"],
        "priority": row["priority"],
        "budget": None if budget_json is None else json.loads(budget_json),
    }


def _answer_for_existing(row, wanted):
    if _request_of(row) == wanted:
        return "duplicate"
    raise ConflictError(f"run_id {wanted['run_id']!r} exists with a different request")


def _public_run(row):
    result_json = row["result_json"]
    return {
        **_request_of(row),
        "state": row["state"],
        "attempts": row["attempts"],
        "result": None if result_json is None else json.loads(result_json),
        "error": row["error"],
    }
