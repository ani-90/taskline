"""Part A under real contention: threads, processes, and workers that die."""

import multiprocessing
import sqlite3
import threading

import pytest

import concurrency_workers as workers
from conftest import request
from taskline import ConflictError, Queue

WAIT = 60  # seconds; a bug should fail a test, never hang it


# Harness


def run_threads(db_path, clock, count, body):
    """Run body(index, queue, barrier) in `count` threads, each with its own Queue.

    The barrier lets the body line the threads up so they really do collide.
    Returns the bodies' results in thread order; re-raises the first error.
    """
    barrier = threading.Barrier(count, timeout=WAIT)
    results, errors = [None] * count, []

    def thread_main(index):
        queue = Queue(db_path, clock)
        try:
            results[index] = body(index, queue, barrier)
        except BaseException as error:
            errors.append(error)
            barrier.abort()  # do not leave the others waiting for us
        finally:
            queue.close()

    threads = [threading.Thread(target=thread_main, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT)
    assert not any(thread.is_alive() for thread in threads), "a thread hung"
    if errors:
        raise errors[0]
    return results


def run_processes(target, db_path, count, payloads=None):
    """Start `count` processes together (spawn, as on Windows); return what each reports."""
    ctx = multiprocessing.get_context("spawn")
    barrier, out = ctx.Barrier(count), ctx.Queue()
    payloads = payloads or [None] * count
    procs = [
        ctx.Process(target=target, args=(db_path, barrier, out, payloads[i])) for i in range(count)
    ]
    for proc in procs:
        proc.start()
    results = [out.get(timeout=WAIT) for _ in procs]
    for proc in procs:
        proc.join(WAIT)
        assert proc.exitcode == 0
    return results


def run_dying_process(target, db_path):
    """Run a child that reports once over a pipe and then dies; return what it sent."""
    ctx = multiprocessing.get_context("spawn")
    parent_end, child_end = ctx.Pipe()
    proc = ctx.Process(target=target, args=(db_path, child_end))
    proc.start()
    assert parent_end.poll(WAIT), "the child never reported"
    message = parent_end.recv()
    proc.join(WAIT)
    assert proc.exitcode == 1  # it died; it did not exit cleanly
    return message


# Submit races


def test_racing_submits_of_the_same_request_give_exactly_one_accepted(queue, db_path, clock):
    rounds, threads = 20, 8

    def body(index, q, barrier):
        outcomes = []
        for number in range(rounds):
            barrier.wait()
            outcomes.append(q.submit(request(f"r{number}")))
        return outcomes

    results = run_threads(db_path, clock, threads, body)

    for number in range(rounds):
        outcomes = sorted(thread_results[number] for thread_results in results)
        assert outcomes == ["accepted"] + ["duplicate"] * (threads - 1)
    assert queue.stats()["queued"] == rounds


def test_racing_submits_of_different_requests_give_one_accepted_and_the_rest_conflict(
    queue, db_path, clock
):
    threads = 8

    def body(index, q, barrier):
        barrier.wait()
        try:
            return q.submit(request(task=f"task {index}"))
        except ConflictError:
            return "conflict"

    results = run_threads(db_path, clock, threads, body)

    assert sorted(results) == ["accepted"] + ["conflict"] * (threads - 1)
    winner = results.index("accepted")
    assert queue.get("r1")["task"] == f"task {winner}"
    assert queue.stats()["queued"] == 1


def test_racing_submits_across_processes_give_exactly_one_accepted(queue, db_path):
    outcomes = run_processes(workers.submit_one, db_path, 4, [request()] * 4)

    assert sorted(outcomes) == ["accepted", "duplicate", "duplicate", "duplicate"]
    assert queue.stats()["queued"] == 1


# Claim races


def test_racing_claims_never_give_one_run_to_two_workers(queue, db_path, clock):
    total, threads = 20, 6
    for number in range(total):
        queue.submit(request(f"r{number:02}", user_id=number + 1))  # one user each: no limit

    def body(index, q, barrier):
        barrier.wait()
        claimed = []
        while (run := q.claim()) is not None:
            claimed.append(run["run_id"])
        return claimed

    results = run_threads(db_path, clock, threads, body)

    everything = [run_id for claimed in results for run_id in claimed]
    assert sorted(everything) == [f"r{number:02}" for number in range(total)]  # all, once each
    assert queue.stats()["running"] == total


def test_racing_claims_across_processes_never_give_one_run_to_two_workers(queue, db_path):
    total = 12
    for number in range(total):
        queue.submit(request(f"r{number:02}", user_id=number + 1))

    results = run_processes(workers.claim_until_empty, db_path, 4)

    everything = [run_id for claimed in results for run_id in claimed]
    assert sorted(everything) == [f"r{number:02}" for number in range(total)]


def test_the_per_user_limit_holds_when_workers_race(queue, db_path, clock):
    for number in range(10):
        queue.submit(request(f"r{number}", user_id=7))  # one busy user; the limit is 2

    def body(index, q, barrier):
        barrier.wait()
        return [run["run_id"] for run in iter(q.claim, None)]

    results = run_threads(db_path, clock, 6, body)

    assert sum(len(claimed) for claimed in results) == 2
    assert queue.stats()["running"] == 2


# Stop against submit


def test_stop_and_submit_racing_always_end_in_one_consistent_state(queue, db_path, clock):
    rounds = 30

    def body(index, q, barrier):
        outcomes = []
        for number in range(rounds):
            barrier.wait()
            if index == 0:
                outcomes.append(q.submit(request(f"r{number}")))
            else:
                outcomes.append(q.stop(f"r{number}"))
        return outcomes

    submits, stops = run_threads(db_path, clock, 2, body)

    for number in range(rounds):
        # Either the run got in first and the stop stopped it, or the stop got in
        # first and the later run was refused. Never a run left able to be claimed.
        assert (submits[number], stops[number]) in {
            ("accepted", "stopped"),
            ("refused_stopped", "tombstoned"),
        }
        assert queue.get(f"r{number}")["state"] == "stopped"
    assert queue.claim() is None


# Workers that die


def test_a_worker_that_dies_holding_a_lease_loses_the_run_when_it_expires(queue, db_path, clock):
    queue.submit(request())

    run = run_dying_process(workers.claim_then_die, db_path)

    assert run["attempt"] == 1
    assert queue.get("r1")["state"] == "running"  # nobody has noticed yet
    assert queue.heartbeat("r1", run["lease_token"]) is True  # the lease was still valid
    clock.advance(30)
    retaken = queue.claim()
    assert retaken["attempt"] == 2
    assert queue.heartbeat("r1", run["lease_token"]) is False  # the dead worker's token
    assert queue.complete("r1", retaken["lease_token"], "ok") is True


def test_a_worker_that_dies_inside_a_transaction_leaves_no_trace_and_no_lock(
    queue, db_path
):
    queue.submit(request())

    assert run_dying_process(workers.die_inside_a_transaction, db_path) == "writing"

    assert queue.get("r1")["state"] == "queued"  # the half-done write was rolled back
    assert queue.claim()["attempt"] == 1  # and we were not locked out


# Opening the file


def test_many_processes_can_open_a_brand_new_file_at_the_same_moment(tmp_path):
    results = run_processes(workers.open_fresh_file, str(tmp_path / "fresh.db"), 6)

    assert results == ["ok"] * 6


# Waiting for the write lock


def test_a_call_waits_for_the_write_lock_and_goes_through_when_it_is_released(db_path, clock):
    Queue(db_path, clock).close()  # create the file and its tables
    queue_ready, go, finished, answer = threading.Event(), threading.Event(), threading.Event(), []

    def submit_when_told():
        queue = Queue(db_path, clock)
        queue_ready.set()
        go.wait(WAIT)
        answer.append(queue.submit(request()))
        queue.close()
        finished.set()

    worker = threading.Thread(target=submit_when_told)
    worker.start()
    assert queue_ready.wait(WAIT)

    holder = sqlite3.connect(db_path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")  # another program is in the middle of a write
    try:
        go.set()
        assert not finished.wait(0.4), "the submit should be waiting for the lock, not failing"
        assert answer == []
    finally:
        holder.execute("COMMIT")
        holder.close()

    assert finished.wait(WAIT), "the submit should go through once the lock is released"
    worker.join(WAIT)
    assert answer == ["accepted"]
