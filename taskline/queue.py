"""A durable run queue on SQLite.

Every public method runs inside one write transaction, so several Queue
objects (threads or processes) can share one file without two of them ever
acting on the same run at the same time.
"""

import json
import secrets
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
    "CREATE INDEX IF NOT EXISTS runs_by_user ON runs (user_id, state)",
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
        with self._txn(reap=False):  # the runs table may not exist yet
            for statement in _SCHEMA:
                self._db.execute(statement)

    @contextmanager
    def _txn(self, *, reap=True):
        """One write transaction: commit if the block ends, roll back if it raises.

        BEGIN IMMEDIATE takes the write lock before the first read, so two
        callers cannot both see "no such run" and then both insert it.

        The clock is read once, after the lock is held, and handed to the block
        as `now`. Expired leases are dealt with first, so every method sees the
        state as it is at `now`, even if nobody has called claim().
        """
        if self._db is None:
            raise RuntimeError("this Queue is closed")
        self._db.execute("BEGIN IMMEDIATE")
        try:
            now = self._clock()
            if reap:
                self._reap_expired(now)
            yield now
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def _reap_expired(self, now):
        """Take back every lease that has run out: requeue the run, or kill it."""
        # A lease is expired when now >= expiry. Clearing the token means no
        # token can ever match this run again; the next claim issues a new one.
        self._db.execute(
            "UPDATE runs SET state = 'dead', error = 'lease_expired', "
            "lease_token = NULL, lease_expiry = NULL "
            "WHERE state = 'running' AND lease_expiry <= ? AND attempts >= ?",
            (now, self._max_attempts),
        )
        self._db.execute(
            "UPDATE runs SET state = 'queued', lease_token = NULL, lease_expiry = NULL, "
            "not_before = NULL "
            "WHERE state = 'running' AND lease_expiry <= ? AND attempts < ?",
            (now, self._max_attempts),
        )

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

    # -- claim and lease -------------------------------------------------

    def claim(self):
        """Give the next eligible run to a worker, under a fresh lease, or None."""
        with self._txn() as now:
            row = self._next_claimable(now)
            if row is None:
                return None
            token = secrets.token_hex(16)
            self._db.execute(
                "UPDATE runs SET state = 'running', attempts = attempts + 1, "
                "lease_token = ?, lease_expiry = ?, not_before = NULL WHERE run_id = ?",
                (token, now + self._lease_seconds, row["run_id"]),
            )
            return _claimed(row, token)

    def _next_claimable(self, now):
        """Highest priority first, then oldest; skip runs that are waiting or whose
        user already has per_user_limit runs going."""
        return self._db.execute(
            "SELECT * FROM runs r "
            "WHERE r.state = 'queued' "
            "  AND (r.not_before IS NULL OR r.not_before <= ?) "
            "  AND (SELECT COUNT(*) FROM runs x "
            "        WHERE x.user_id = r.user_id AND x.state = 'running') < ? "
            "ORDER BY r.priority DESC, r.seq ASC LIMIT 1",
            (now, self._per_user_limit),
        ).fetchone()

    def heartbeat(self, run_id, lease_token):
        """Extend the lease to now + lease_seconds if this token still holds it."""
        with self._txn() as now:
            if not _holds_lease(self._select_run(run_id), lease_token, now):
                return False
            self._db.execute(
                "UPDATE runs SET lease_expiry = ? WHERE run_id = ?",
                (now + self._lease_seconds, run_id),
            )
            return True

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


def _holds_lease(row, lease_token, now):
    """True only for the current token, on a running run, before its expiry."""
    return (
        row is not None
        and row["state"] == "running"
        and row["lease_token"] == lease_token
        and now < row["lease_expiry"]
    )


def _claimed(row, lease_token):
    """What claim() hands to the worker: the request, the attempt number and the token."""
    return {**_request_of(row), "attempt": row["attempts"] + 1, "lease_token": lease_token}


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
