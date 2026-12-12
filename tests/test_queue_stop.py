import pytest

from conftest import request
from taskline import ConflictError


# Stopping a run that exists


def test_stopping_a_queued_run_means_it_is_never_claimed(queue):
    queue.submit(request())

    assert queue.stop("r1") == "stopped"

    assert queue.get("r1")["state"] == "stopped"
    assert queue.claim() is None
    assert queue.stats()["stopped"] == 1


def test_stopping_a_running_run_kills_its_lease(queue):
    queue.submit(request())
    run = queue.claim()

    assert queue.stop("r1") == "stopped"

    token = run["lease_token"]
    assert queue.heartbeat("r1", token) is False
    assert queue.complete("r1", token, "late") is False
    assert queue.fail("r1", token, "late", retryable=True) is False
    assert queue.get("r1")["state"] == "stopped"
    assert queue.get("r1")["result"] is None


def test_a_stopped_run_stays_stopped_when_time_passes(queue, clock):
    queue.submit(request())
    queue.claim()
    queue.stop("r1")

    clock.advance(1000)

    assert queue.get("r1")["state"] == "stopped"
    assert queue.claim() is None


def test_stopping_a_run_that_is_waiting_out_a_retry_delay(queue, clock):
    queue.submit(request())
    queue.fail("r1", queue.claim()["lease_token"], "down", retryable=True)

    assert queue.stop("r1") == "stopped"

    clock.advance(10)
    assert queue.claim() is None


def test_a_run_whose_lease_just_expired_is_stopped_not_running(queue, clock):
    queue.submit(request())
    queue.claim()
    clock.advance(30)  # expired, attempts left: it is queued again

    assert queue.stop("r1") == "stopped"


def test_a_run_that_died_of_an_expired_lease_is_already_finished(open_queue, clock):
    queue = open_queue(max_attempts=1)
    queue.submit(request())
    queue.claim()
    clock.advance(30)  # dead: no attempts left

    assert queue.stop("r1") == "already_finished"
    assert queue.get("r1")["state"] == "dead"


@pytest.mark.parametrize("finish", ["done", "failed", "dead", "stopped"])
def test_stopping_a_finished_run_changes_nothing(open_queue, finish):
    queue = open_queue(max_attempts=1)
    queue.submit(request())
    if finish == "stopped":
        queue.stop("r1")
    else:
        token = queue.claim()["lease_token"]
        if finish == "done":
            queue.complete("r1", token, "ok")
        else:
            queue.fail("r1", token, "no", retryable=(finish == "dead"))
    before = queue.get("r1")

    assert queue.stop("r1") == "already_finished"
    assert queue.get("r1") == before


# A stop that arrives before its run


def test_stopping_an_unknown_run_leaves_a_tombstone(queue):
    assert queue.stop("r1") == "tombstoned"

    assert queue.get("r1") is None
    assert queue.stats()["stopped"] == 0


def test_a_run_submitted_after_its_stop_is_refused_and_stored_stopped(queue):
    queue.stop("r1")

    assert queue.submit(request()) == "refused_stopped"

    assert queue.get("r1")["state"] == "stopped"
    assert queue.get("r1")["attempts"] == 0
    assert queue.claim() is None
    assert queue.stats()["stopped"] == 1


def test_the_refused_request_is_then_an_ordinary_stopped_run(queue):
    queue.stop("r1")
    queue.submit(request())

    assert queue.submit(request()) == "duplicate"
    assert queue.stop("r1") == "already_finished"
    with pytest.raises(ConflictError):
        queue.submit(request(task="something else"))


def test_a_tombstone_only_covers_its_own_run(queue):
    queue.stop("r1")

    assert queue.submit(request("r2")) == "accepted"


def test_a_tombstone_is_alive_just_before_its_ttl(queue, clock):
    queue.stop("r1")
    clock.advance(59)

    assert queue.submit(request()) == "refused_stopped"


def test_a_tombstone_is_gone_exactly_at_its_ttl(queue, clock):
    queue.stop("r1")
    clock.advance(60)

    assert queue.submit(request()) == "accepted"
    assert queue.get("r1")["state"] == "queued"


def test_the_ttl_is_configurable(open_queue, clock):
    queue = open_queue(tombstone_ttl_seconds=5)
    queue.stop("r1")
    clock.advance(5)

    assert queue.submit(request()) == "accepted"


def test_a_second_stop_for_an_unknown_run_restarts_the_tombstone_clock(queue, clock):
    queue.stop("r1")
    clock.advance(40)
    assert queue.stop("r1") == "tombstoned"
    clock.advance(40)  # 80s after the first stop, 40s after the second

    assert queue.submit(request()) == "refused_stopped"


def test_tombstones_survive_a_reopen(db_path, clock):
    from taskline import Queue

    first = Queue(db_path, clock)
    first.stop("r1")
    first.close()

    second = Queue(db_path, clock)
    try:
        assert second.submit(request()) == "refused_stopped"
    finally:
        second.close()
