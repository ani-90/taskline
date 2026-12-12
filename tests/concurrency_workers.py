"""Functions that run in child processes for test_queue_concurrency.py.

They live at module level because Windows starts children with `spawn`: the
child imports this module by name and cannot see functions defined inside a test.
"""

import os
import traceback

from taskline import ConflictError, Queue

START = 1000.0


class FixedClock:
    """A clock that never moves. A class (not a lambda) so it can be pickled."""

    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now


def submit_one(db_path, barrier, out, request):
    queue = Queue(db_path, FixedClock())
    barrier.wait()
    try:
        out.put(queue.submit(request))
    except ConflictError:
        out.put("conflict")
    finally:
        queue.close()


def claim_until_empty(db_path, barrier, out, _unused):
    queue = Queue(db_path, FixedClock())
    barrier.wait()
    claimed = []
    while (run := queue.claim()) is not None:
        claimed.append(run["run_id"])
    out.put(claimed)
    queue.close()


def open_fresh_file(db_path, barrier, out, _unused):
    barrier.wait()
    try:
        queue = Queue(db_path, FixedClock())
        queue.stats()
        queue.close()
        out.put("ok")
    except Exception:  # the test wants to see which error, not crash here
        out.put(traceback.format_exc())


def claim_then_die(db_path, conn):
    """Take a lease, report the token, and die without telling the queue anything."""
    queue = Queue(db_path, FixedClock())
    conn.send(queue.claim())  # Pipe.send is synchronous, so it lands before we die
    os._exit(1)


def die_inside_a_transaction(db_path, conn):
    """Write inside an open transaction, then die before it commits."""
    queue = Queue(db_path, FixedClock())
    with queue._txn():  # deliberately private: nothing public can stop mid-write
        queue._db.execute("UPDATE runs SET state = 'done', result_json = '\"x\"'")
        conn.send("writing")
        os._exit(1)
