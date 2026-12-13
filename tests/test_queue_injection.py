"""Text that looks like SQL is only ever data.

Every query binds its values with `?`, so none of these can change what a query does.
If someone later builds a query by gluing text together, these tests fail.
"""

import pytest

from conftest import request
from taskline import ValidationError

ATTACKS = [
    "'; DROP TABLE runs; --",
    "x'); DROP TABLE runs; --",
    "Robert'); DROP TABLE runs;--",
    '" OR "1"="1',
    "1 OR 1=1",
    "a'; DELETE FROM tombstones; --",
]


def tables(queue):
    rows = queue._db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row[0] for row in rows}


@pytest.mark.parametrize("attack", ATTACKS)
def test_attack_text_in_a_task_is_stored_as_plain_text(queue, attack):
    assert queue.submit(request(task=attack)) == "accepted"

    assert queue.get("r1")["task"] == attack
    assert {"runs", "tombstones"} <= tables(queue)
    assert queue.stats()["queued"] == 1


@pytest.mark.parametrize("attack", ATTACKS)
@pytest.mark.parametrize("field", ["run_id", "user_id"])
def test_attack_text_in_an_id_is_refused_and_stores_nothing(queue, attack, field):
    with pytest.raises(ValidationError):
        queue.submit(request(**{field: attack}))

    assert sum(queue.stats().values()) == 0


@pytest.mark.parametrize("attack", ATTACKS)
def test_attack_text_as_an_id_in_the_other_methods_changes_nothing(queue, attack):
    queue.submit(request("r1"))

    assert queue.get(attack) is None
    assert queue.heartbeat(attack, attack) is False
    assert queue.complete(attack, attack, "x") is False
    assert queue.fail(attack, attack, "e", False) is False
    assert queue.stop(attack) == "tombstoned"

    assert queue.get("r1")["state"] == "queued"
    assert {"runs", "tombstones"} <= tables(queue)


@pytest.mark.parametrize("attack", ATTACKS)
def test_attack_text_in_a_result_or_an_error_is_stored_as_plain_text(queue, attack):
    queue.submit(request("a"))
    queue.complete("a", queue.claim()["lease_token"], attack)
    queue.submit(request("b"))
    queue.fail("b", queue.claim()["lease_token"], attack, False)

    assert queue.get("a")["result"] == attack
    assert queue.get("b")["error"] == attack
    assert queue.stats()["done"] == 1 and queue.stats()["failed"] == 1


def test_a_wrong_token_that_looks_like_sql_does_not_match_every_run(queue):
    # "' OR '1'='1" would match any row if it were pasted into the query.
    queue.submit(request("r1"))
    queue.claim()

    assert queue.heartbeat("r1", "' OR '1'='1") is False
