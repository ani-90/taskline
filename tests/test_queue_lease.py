import pytest

from conftest import request
from taskline import Queue


@pytest.fixture
def run(queue):
    """A submitted and claimed run, claimed at t=1000 so its lease ends at t=1030."""
    queue.submit(request())
    return queue.claim()


# Expiry


def test_a_lease_is_still_held_just_before_its_expiry(queue, clock, run):
    clock.advance(29)

    assert queue.get("r1")["state"] == "running"
    assert queue.claim() is None


def test_a_lease_is_expired_exactly_at_its_expiry(queue, clock, run):
    clock.advance(29)
    clock.advance(1)

    assert queue.get("r1")["state"] == "queued"


def test_expiry_shows_in_get_and_stats_without_anyone_claiming(queue, clock, run):
    clock.advance(30)

    assert queue.get("r1")["state"] == "queued"
    stats = queue.stats()
    assert (stats["queued"], stats["running"]) == (1, 0)


def test_an_expired_run_goes_to_the_next_claim_with_a_new_attempt_and_token(queue, clock, run):
    clock.advance(30)

    second = queue.claim()

    assert second["run_id"] == "r1"
    assert second["attempt"] == 2
    assert second["lease_token"] != run["lease_token"]


def test_a_run_that_keeps_expiring_ends_dead_with_lease_expired(open_queue, clock):
    queue = open_queue(max_attempts=2)
    queue.submit(request())
    queue.claim()
    clock.advance(30)
    queue.claim()
    clock.advance(30)

    run = queue.get("r1")

    assert (run["state"], run["error"], run["attempts"]) == ("dead", "lease_expired", 2)
    assert queue.claim() is None
    assert queue.stats()["dead"] == 1


# Heartbeat


def test_a_heartbeat_extends_the_lease_from_now_not_from_the_old_expiry(queue, clock, run):
    clock.advance(20)  # t=1020, lease would end at 1030

    assert queue.heartbeat("r1", run["lease_token"]) is True  # now ends at 1050

    clock.advance(20)  # t=1040: past the old expiry
    assert queue.get("r1")["state"] == "running"
    clock.advance(9)  # t=1049
    assert queue.get("r1")["state"] == "running"
    clock.advance(1)  # t=1050
    assert queue.get("r1")["state"] == "queued"


def test_a_heartbeat_with_the_wrong_token_changes_nothing(queue, clock, run):
    clock.advance(20)

    assert queue.heartbeat("r1", "not-the-token") is False

    clock.advance(10)  # t=1030, the original expiry
    assert queue.get("r1")["state"] == "queued"


@pytest.mark.parametrize("token", [None, "", 5])
def test_a_heartbeat_with_a_junk_token_is_false(queue, run, token):
    assert queue.heartbeat("r1", token) is False


def test_a_heartbeat_for_an_unknown_run_is_false(queue):
    assert queue.heartbeat("nope", "x") is False


def test_a_heartbeat_for_a_run_nobody_claimed_is_false(queue):
    queue.submit(request())

    assert queue.heartbeat("r1", "x") is False


def test_a_heartbeat_after_the_lease_expired_is_false_and_does_not_revive_it(queue, clock, run):
    clock.advance(30)

    assert queue.heartbeat("r1", run["lease_token"]) is False
    assert queue.get("r1")["state"] == "queued"


def test_an_old_token_is_dead_once_the_run_is_claimed_again(queue, clock, run):
    clock.advance(30)
    second = queue.claim()

    assert queue.heartbeat("r1", run["lease_token"]) is False
    assert queue.heartbeat("r1", second["lease_token"]) is True


# Durability


def test_a_new_queue_on_the_same_file_honours_a_token_given_out_earlier(db_path, clock, run):
    other = Queue(db_path, clock)
    try:
        assert other.heartbeat("r1", run["lease_token"]) is True
        assert other.claim() is None
    finally:
        other.close()


def test_leases_expire_for_every_queue_on_the_file(db_path, clock, run):
    other = Queue(db_path, clock)
    try:
        clock.advance(30)
        assert other.get("r1")["state"] == "queued"
    finally:
        other.close()
