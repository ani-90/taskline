from conftest import request

MONEY = {"amount_minor": 5400, "currency": "INR"}


def claimed_ids(queue, count):
    return [queue.claim()["run_id"] for _ in range(count)]


def test_claiming_from_an_empty_queue_gives_none(queue):
    assert queue.claim() is None


def test_a_claim_returns_the_request_the_attempt_and_a_token(queue):
    queue.submit(request(priority=7, budget=MONEY))

    run = queue.claim()

    assert {key: run[key] for key in run if key != "lease_token"} == {
        "run_id": "r1", "user_id": 1, "task": "book a bus to Mysuru",
        "priority": 7, "budget": MONEY, "attempt": 1,
    }
    assert isinstance(run["lease_token"], str) and run["lease_token"]


def test_a_claimed_run_is_running_and_counted(queue):
    queue.submit(request())

    queue.claim()

    assert queue.get("r1")["state"] == "running"
    assert queue.get("r1")["attempts"] == 1
    assert queue.stats()["running"] == 1


def test_a_claimed_run_is_not_given_out_twice(queue):
    queue.submit(request())

    assert queue.claim() is not None
    assert queue.claim() is None


def test_every_claim_gets_a_different_token(queue):
    queue.submit(request("r1", user_id=1))
    queue.submit(request("r2", user_id=2))

    assert queue.claim()["lease_token"] != queue.claim()["lease_token"]


def test_higher_priority_goes_first_and_ties_keep_submit_order(open_queue):
    queue = open_queue(per_user_limit=10)
    for run_id, priority in [("a", 5), ("b", 9), ("c", 5), ("d", 9), ("e", 0)]:
        queue.submit(request(run_id, priority=priority))

    assert claimed_ids(queue, 5) == ["b", "d", "a", "c", "e"]


def test_a_user_at_the_limit_is_skipped_but_other_users_still_get_work(open_queue):
    queue = open_queue(per_user_limit=2)
    for run_id in ("a1", "a2", "a3"):
        queue.submit(request(run_id, user_id=1, priority=9))
    queue.submit(request("b1", user_id=2, priority=1))

    assert claimed_ids(queue, 3) == ["a1", "a2", "b1"]  # a3 is skipped, b1 is not
    assert queue.claim() is None


def test_an_expired_lease_frees_the_users_slot(open_queue, clock):
    queue = open_queue(per_user_limit=1)
    queue.submit(request("r1"))
    queue.submit(request("r2"))
    assert queue.claim()["run_id"] == "r1"
    assert queue.claim() is None  # r2 is blocked by the limit

    clock.advance(30)

    assert queue.claim()["run_id"] == "r1"  # r1 came back first, in submit order


def test_attempts_count_claims(queue, clock):
    queue.submit(request())
    queue.claim()
    clock.advance(30)
    queue.claim()

    assert queue.get("r1")["attempts"] == 2
