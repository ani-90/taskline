import pytest

from helpers import Clock
from taskline import ConflictError, Queue, ValidationError

MONEY = {"amount_minor": 5400, "currency": "INR"}


def request(run_id="r1", **overrides):
    return {"run_id": run_id, "user_id": 1, "task": "book a bus to Mysuru", **overrides}


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "taskline.db")


@pytest.fixture
def queue(db_path):
    queue = Queue(db_path, Clock())
    yield queue
    queue.close()


# submit: accepted


def test_a_new_run_is_accepted_and_stored_as_queued(queue):
    assert queue.submit(request(priority=7, budget=MONEY)) == "accepted"

    assert queue.get("r1") == {
        "run_id": "r1", "user_id": 1, "task": "book a bus to Mysuru", "priority": 7,
        "budget": MONEY, "state": "queued", "attempts": 0, "result": None, "error": None,
    }


def test_omitted_fields_are_stored_as_their_defaults(queue):
    queue.submit(request())

    run = queue.get("r1")

    assert (run["priority"], run["budget"]) == (5, None)


def test_the_task_is_stored_exactly_as_given(queue):
    queue.submit(request(task="  pay  now \n"))

    assert queue.get("r1")["task"] == "  pay  now \n"


def test_an_unknown_run_is_none(queue):
    assert queue.get("nope") is None


# submit: duplicate and conflict


def test_the_same_request_again_is_a_duplicate(queue):
    queue.submit(request(priority=7, budget=MONEY))

    assert queue.submit(request(priority=7, budget=MONEY)) == "duplicate"
    assert queue.stats()["queued"] == 1


def test_explicit_defaults_are_the_same_request_as_omitted_ones(queue):
    queue.submit(request())

    assert queue.submit(request(priority=5, budget=None)) == "duplicate"


def test_key_order_does_not_make_a_request_different(queue):
    queue.submit(request(budget=MONEY))

    reordered = {"budget": {"currency": "INR", "amount_minor": 5400}, "task": "book a bus to Mysuru",
                 "user_id": 1, "run_id": "r1"}
    assert queue.submit(reordered) == "duplicate"


@pytest.mark.parametrize(
    "change",
    [
        {"task": "book a flight"},
        {"user_id": 2},
        {"priority": 6},
        {"budget": MONEY},
    ],
)
def test_a_changed_request_under_the_same_id_is_a_conflict(queue, change):
    queue.submit(request())
    before = queue.get("r1")

    with pytest.raises(ConflictError):
        queue.submit(request(**change))

    assert queue.get("r1") == before
    assert queue.stats()["queued"] == 1


def test_a_changed_budget_is_a_conflict_even_when_only_the_amount_differs(queue):
    queue.submit(request(budget=MONEY))

    with pytest.raises(ConflictError):
        queue.submit(request(budget={"amount_minor": 5401, "currency": "INR"}))


# submit: invalid


def test_an_invalid_request_raises_and_stores_nothing(queue):
    with pytest.raises(ValidationError):
        queue.submit(request(budget={"amount_minor": 54.0, "currency": "INR"}))

    assert queue.get("r1") is None
    assert queue.stats()["queued"] == 0


# stats


def test_stats_has_all_six_keys_even_when_empty(queue):
    assert queue.stats() == {
        "queued": 0, "running": 0, "done": 0, "failed": 0, "dead": 0, "stopped": 0,
    }


def test_stats_counts_runs(queue):
    queue.submit(request("r1"))
    queue.submit(request("r2"))

    assert queue.stats()["queued"] == 2


# durability and close


def test_a_new_queue_on_the_same_file_sees_the_runs(db_path):
    first = Queue(db_path, Clock())
    first.submit(request(budget=MONEY))
    first.close()

    second = Queue(db_path, Clock())
    try:
        assert second.get("r1")["budget"] == MONEY
        assert second.submit(request(budget=MONEY)) == "duplicate"
    finally:
        second.close()


def test_two_open_queues_share_one_file(db_path):
    one, two = Queue(db_path, Clock()), Queue(db_path, Clock())
    try:
        one.submit(request())
        assert two.get("r1")["state"] == "queued"
        assert two.submit(request()) == "duplicate"
    finally:
        one.close()
        two.close()


def test_close_twice_is_harmless_and_a_closed_queue_refuses_work(db_path):
    queue = Queue(db_path, Clock())
    queue.close()
    queue.close()

    with pytest.raises(RuntimeError):
        queue.get("r1")


def test_a_user_id_larger_than_sqlite_can_hold_still_works(queue):
    # "an integer above 0" has no upper bound; SQLite's own integers stop at 2**63 - 1.
    huge = 2**70
    assert queue.submit(request(user_id=huge)) == "accepted"
    assert queue.submit(request(user_id=huge)) == "duplicate"
    with pytest.raises(ConflictError):
        queue.submit(request(user_id=huge + 1))
    assert queue.claim()["user_id"] == huge
    assert queue.get("r1")["user_id"] == huge


def test_the_per_user_limit_still_groups_huge_user_ids(db_path):
    queue = Queue(db_path, Clock(), per_user_limit=1)
    huge = 2**70
    queue.submit(request("a", user_id=huge))
    queue.submit(request("b", user_id=huge))
    queue.submit(request("c", user_id=huge + 1))
    assert [queue.claim()["run_id"], queue.claim()["run_id"], queue.claim()] == ["a", "c", None]
    queue.close()
