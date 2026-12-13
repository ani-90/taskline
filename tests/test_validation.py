import copy

import pytest

from taskline import ValidationError
from taskline.validation import validate_request

MONEY = {"amount_minor": 5400, "currency": "INR"}


def request(**overrides):
    base = {"run_id": "r1", "user_id": 1, "task": "book a bus"}
    base.update(overrides)
    return base


def without(key):
    base = request()
    del base[key]
    return base


def refused(req):
    with pytest.raises(ValidationError):
        validate_request(req)


# Happy paths


def test_a_minimal_request_gets_its_defaults():
    assert validate_request(request()) == {
        "run_id": "r1", "user_id": 1, "task": "book a bus", "priority": 5, "budget": None,
    }


def test_a_full_request_passes_through():
    full = request(priority=9, budget=MONEY)
    assert validate_request(full) == full


def test_explicit_defaults_normalise_the_same_as_omitted_ones():
    explicit = request(priority=5, budget=None)
    assert validate_request(explicit) == validate_request(request())


def test_key_order_does_not_matter():
    shuffled = {"task": "book a bus", "user_id": 1, "run_id": "r1"}
    assert validate_request(shuffled) == validate_request(request())


def test_the_input_is_not_modified_and_the_budget_is_copied():
    original = request(budget=dict(MONEY))
    snapshot = copy.deepcopy(original)

    result = validate_request(original)

    assert original == snapshot
    assert result["budget"] is not original["budget"]


def test_the_task_is_kept_exactly_as_given():
    assert validate_request(request(task="  pay  now \n"))["task"] == "  pay  now \n"


# Request shape


@pytest.mark.parametrize("bad", [None, [], "r1", 5])
def test_a_request_that_is_not_a_dict_is_refused(bad):
    refused(bad)


@pytest.mark.parametrize("key", ["run_id", "user_id", "task"])
def test_a_missing_required_key_is_refused(key):
    refused(without(key))


def test_an_unknown_key_is_refused():
    refused(request(color="red"))


def test_a_non_string_key_is_refused():
    refused({**request(), 7: "x"})


# run_id


@pytest.mark.parametrize("good", ["a", "A-z_0", "x" * 64])
def test_good_run_ids(good):
    assert validate_request(request(run_id=good))["run_id"] == good


@pytest.mark.parametrize("bad", ["", "x" * 65, "a b", "a/b", "é", "abc\n", 5, None, b"r1"])
def test_bad_run_ids_are_refused(bad):
    refused(request(run_id=bad))


# Integers: user_id, priority, amount_minor


@pytest.mark.parametrize("bad", [True, 1.0, "1", None, 0, -1])
def test_bad_user_ids_are_refused(bad):
    refused(request(user_id=bad))


@pytest.mark.parametrize("good", [0, 5, 9])
def test_good_priorities(good):
    assert validate_request(request(priority=good))["priority"] == good


@pytest.mark.parametrize("bad", [-1, 10, True, False, 5.0, "5", None])
def test_bad_priorities_are_refused(bad):
    refused(request(priority=bad))


# task


@pytest.mark.parametrize("good", ["x", "x" * 2000, " x ", "é" * 2000])
def test_good_tasks(good):
    assert validate_request(request(task=good))["task"] == good


@pytest.mark.parametrize("bad", ["", " ", "   ", "\n\t", "x" * 2001, 5, None])
def test_bad_tasks_are_refused(bad):
    refused(request(task=bad))


# budget


def test_a_zero_amount_is_allowed():
    budget = {"amount_minor": 0, "currency": "USD"}
    assert validate_request(request(budget=budget))["budget"] == budget


@pytest.mark.parametrize("bad", [[], "INR", 5400])
def test_a_budget_that_is_not_a_dict_is_refused(bad):
    refused(request(budget=bad))


@pytest.mark.parametrize(
    "bad",
    [
        {"amount_minor": 5400},
        {"currency": "INR"},
        {},
        {**MONEY, "note": "x"},
    ],
)
def test_a_budget_with_missing_or_extra_keys_is_refused(bad):
    refused(request(budget=bad))


@pytest.mark.parametrize("bad", [54.0, True, "5400", None, -1])
def test_bad_amounts_are_refused(bad):
    refused(request(budget={"amount_minor": bad, "currency": "INR"}))


@pytest.mark.parametrize("bad", ["inr", "IN", "INRX", "I1R", "İNR", "IN ", "", 5, None])
def test_bad_currencies_are_refused(bad):
    refused(request(budget={"amount_minor": 1, "currency": bad}))


def test_a_task_that_cannot_be_stored_as_text_is_a_validation_error():
    # A lone surrogate is a valid Python str but has no UTF-8 form, so the database
    # could not store it. It must be refused cleanly, not crash inside sqlite.
    with pytest.raises(ValidationError):
        validate_request(request(task="a\ud800b"))


def test_ordinary_unusual_text_is_still_fine():
    for task in ("a\x00b", "\U0001F680 to Mysuru", "café"):
        assert validate_request(request(task=task))["task"] == task


# Text the database cannot hold (a lone surrogate) never crashes a queue method


def test_a_run_id_the_database_cannot_hold_is_simply_unknown(queue):
    bad = "\ud800"

    assert queue.get(bad) is None
    assert queue.stop(bad) == "tombstoned"
    assert queue.heartbeat(bad, "token") is False
    assert queue.complete(bad, "token", 1) is False
    assert queue.fail(bad, "token", "e", False) is False
    assert queue.stats()["stopped"] == 0
