import pytest

from taskline import Tool
from taskline.arguments import check_args

TOOL = Tool("t", print, {"name": str, "count": int, "ratio": float, "flag": bool})
GOOD = {"name": "x", "count": 3, "ratio": 0.5, "flag": True}


def with_(**changes):
    return {**GOOD, **changes}


def test_args_that_fit_are_accepted():
    assert check_args(TOOL, GOOD) is None


def test_a_tool_with_no_params_takes_empty_args():
    assert check_args(Tool("t", print), {}) is None


@pytest.mark.parametrize("args", [with_(ratio=2), with_(ratio=-1), with_(ratio=0)])
def test_a_float_param_also_takes_an_int(args):
    assert check_args(TOOL, args) is None


def test_a_missing_key_is_a_problem():
    args = dict(GOOD)
    del args["count"]

    assert "missing args: ['count']" in check_args(TOOL, args)


def test_an_extra_key_is_a_problem():
    assert "unexpected args: ['bonus']" in check_args(TOOL, with_(bonus=1))


def test_empty_args_for_a_tool_that_needs_some_are_a_problem():
    assert check_args(TOOL, {}) is not None


@pytest.mark.parametrize(
    "changes",
    [
        {"count": True},  # True is an int in Python, but not here
        {"count": 4.0},
        {"count": "4"},
        {"count": None},
        {"name": 5},
        {"name": None},
        {"name": b"x"},
        {"flag": 1},
        {"flag": "true"},
        {"flag": None},
        {"ratio": True},  # a float param takes an int, never a bool
        {"ratio": "0.5"},
        {"ratio": None},
    ],
)
def test_wrong_types_are_refused(changes):
    assert check_args(TOOL, with_(**changes)) is not None


def test_the_description_names_the_param_and_both_types():
    assert check_args(TOOL, with_(count="4")) == "count must be int, got str"


def test_the_description_never_contains_the_values():
    problem = check_args(TOOL, with_(name=12345678, count="hunter2-secret"))

    assert "12345678" not in problem
    assert "hunter2" not in problem


def test_several_problems_are_all_reported():
    problem = check_args(TOOL, {"name": 5, "bonus": 1})

    assert "missing args" in problem
    assert "unexpected args" in problem
    assert "name must be str" in problem
