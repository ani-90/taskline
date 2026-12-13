import pytest

from conftest import request
from taskline import ValidationError


@pytest.fixture
def run(queue):
    """A submitted and claimed run (attempt 1)."""
    queue.submit(request())
    return queue.claim()


def reclaim_after(queue, clock, seconds):
    clock.advance(seconds)
    return queue.claim()


# complete


def test_complete_stores_the_result_and_finishes_the_run(queue, run):
    assert queue.complete("r1", run["lease_token"], {"seat": "12A", "tags": [1, None]}) is True

    stored = queue.get("r1")
    assert stored["state"] == "done"
    assert stored["result"] == {"seat": "12A", "tags": [1, None]}
    assert stored["error"] is None
    assert queue.stats()["done"] == 1


@pytest.mark.parametrize("result", [None, 0, "", [], {"ok": False}])
def test_any_json_value_is_a_valid_result(queue, run, result):
    assert queue.complete("r1", run["lease_token"], result) is True
    assert queue.get("r1")["result"] == result


def test_a_run_cannot_be_completed_twice(queue, run):
    queue.complete("r1", run["lease_token"], "first")

    assert queue.complete("r1", run["lease_token"], "second") is False
    assert queue.get("r1")["result"] == "first"


def test_complete_with_the_wrong_token_changes_nothing(queue, run):
    assert queue.complete("r1", "wrong", "x") is False
    assert queue.get("r1")["state"] == "running"


def test_complete_for_an_unknown_run_is_false(queue):
    assert queue.complete("nope", "x", "x") is False


def test_complete_after_the_lease_expired_is_false(queue, clock, run):
    clock.advance(30)

    assert queue.complete("r1", run["lease_token"], "late") is False
    assert queue.get("r1")["result"] is None


def test_an_old_token_cannot_complete_a_run_another_worker_holds(queue, clock, run):
    second = reclaim_after(queue, clock, 30)

    assert queue.complete("r1", run["lease_token"], "stale") is False
    assert queue.complete("r1", second["lease_token"], "fresh") is True
    assert queue.get("r1")["result"] == "fresh"


def circular():
    loop = []
    loop.append(loop)
    return loop


@pytest.mark.parametrize("bad", [{1, 2}, object(), float("nan"), float("inf"), circular()])
def test_a_result_json_cannot_hold_raises_and_the_run_stays_running(queue, run, bad):
    with pytest.raises(ValidationError):
        queue.complete("r1", run["lease_token"], bad)

    assert queue.get("r1")["state"] == "running"
    assert queue.heartbeat("r1", run["lease_token"]) is True
    assert queue.complete("r1", run["lease_token"], "good") is True


def test_a_stale_token_gets_false_even_with_a_bad_result(queue, clock, run):
    clock.advance(30)

    assert queue.complete("r1", run["lease_token"], {1, 2}) is False


# fail


def test_a_non_retryable_failure_is_final(queue, run):
    assert queue.fail("r1", run["lease_token"], "card declined", retryable=False) is True

    stored = queue.get("r1")
    assert (stored["state"], stored["error"]) == ("failed", "card declined")
    assert queue.claim() is None


def test_a_retryable_failure_requeues_with_the_error_kept(queue, run):
    assert queue.fail("r1", run["lease_token"], "site was down", retryable=True) is True

    stored = queue.get("r1")
    assert (stored["state"], stored["error"], stored["attempts"]) == ("queued", "site was down", 1)


def test_backoff_doubles_with_each_attempt(queue, clock, run):
    queue.fail("r1", run["lease_token"], "down", retryable=True)  # waits 2s
    assert queue.claim() is None
    assert reclaim_after(queue, clock, 1) is None
    second = reclaim_after(queue, clock, 1)  # t+2: claimable at the exact boundary
    assert second["attempt"] == 2

    queue.fail("r1", second["lease_token"], "down", retryable=True)  # waits 4s
    assert reclaim_after(queue, clock, 3) is None
    third = reclaim_after(queue, clock, 1)
    assert third["attempt"] == 3


def test_the_backoff_base_is_configurable(open_queue, clock):
    queue = open_queue(backoff_base_seconds=10)
    queue.submit(request())
    run = queue.claim()
    queue.fail("r1", run["lease_token"], "down", retryable=True)

    assert reclaim_after(queue, clock, 9) is None
    assert reclaim_after(queue, clock, 1)["attempt"] == 2


def test_a_retryable_failure_on_the_last_attempt_is_dead(open_queue, clock):
    queue = open_queue(max_attempts=2)
    queue.submit(request())
    queue.fail("r1", queue.claim()["lease_token"], "down", retryable=True)
    last = reclaim_after(queue, clock, 2)

    assert queue.fail("r1", last["lease_token"], "still down", retryable=True) is True

    stored = queue.get("r1")
    assert (stored["state"], stored["error"], stored["attempts"]) == ("dead", "still down", 2)
    assert queue.claim() is None


def test_completing_a_retried_run_clears_the_old_error(queue, clock, run):
    queue.fail("r1", run["lease_token"], "down", retryable=True)
    second = reclaim_after(queue, clock, 2)

    queue.complete("r1", second["lease_token"], "ok")

    assert queue.get("r1")["error"] is None


def test_fail_with_a_stale_token_changes_nothing(queue, clock, run):
    second = reclaim_after(queue, clock, 30)

    assert queue.fail("r1", run["lease_token"], "stale", retryable=False) is False

    stored = queue.get("r1")
    assert (stored["state"], stored["error"]) == ("running", None)
    assert queue.heartbeat("r1", second["lease_token"]) is True


def test_fail_for_an_unknown_run_is_false(queue):
    assert queue.fail("nope", "x", "boom", retryable=True) is False


def test_the_error_must_be_a_string(queue, run):
    with pytest.raises(ValidationError):
        queue.fail("r1", run["lease_token"], 500, retryable=False)

    assert queue.get("r1")["state"] == "running"


# A duplicate is a duplicate in every state


def to_done(queue):
    queue.complete("r1", queue.claim()["lease_token"], "ok")


def to_failed(queue):
    queue.fail("r1", queue.claim()["lease_token"], "no", retryable=False)


def to_dead(queue):
    queue.fail("r1", queue.claim()["lease_token"], "no", retryable=True)  # max_attempts=1


def to_stopped(queue):
    queue.stop("r1")


def to_running(queue):
    queue.claim()


@pytest.mark.parametrize("reach", [to_done, to_failed, to_dead, to_stopped, to_running])
def test_the_same_request_is_a_duplicate_whatever_state_the_run_is_in(open_queue, reach):
    queue = open_queue(max_attempts=1)
    queue.submit(request())
    reach(queue)
    before = queue.get("r1")

    assert queue.submit(request()) == "duplicate"
    assert queue.get("r1") == before


# A retried run keeps its place in line


def test_a_retried_run_keeps_its_original_submit_order(open_queue, clock):
    queue = open_queue(per_user_limit=9)
    queue.submit(request("older", user_id=1))
    queue.submit(request("newer", user_id=2))
    older = queue.claim()
    assert older["run_id"] == "older"
    queue.fail("older", older["lease_token"], "site down", retryable=True)

    clock.advance(2)  # the 2 s backoff is over

    assert [queue.claim()["run_id"], queue.claim()["run_id"]] == ["older", "newer"]


def test_a_retried_run_still_loses_to_a_higher_priority_run(open_queue, clock):
    queue = open_queue(per_user_limit=9)
    queue.submit(request("older", user_id=1, priority=5))
    older = queue.claim()
    queue.fail("older", older["lease_token"], "site down", retryable=True)
    queue.submit(request("urgent", user_id=2, priority=9))

    clock.advance(2)

    assert [queue.claim()["run_id"], queue.claim()["run_id"]] == ["urgent", "older"]


def test_fail_refuses_error_text_the_database_cannot_hold(queue, run):
    with pytest.raises(ValidationError):
        queue.fail("r1", run["lease_token"], "bad \ud800 text", retryable=False)

    assert queue.get("r1")["state"] == "running"  # nothing changed
