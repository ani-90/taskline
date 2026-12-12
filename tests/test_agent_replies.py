import pytest

from helpers import call, final
from taskline.replies import BadReply, Final, ToolCall, parse_reply


# Good replies


def test_a_tool_call():
    assert parse_reply(call("search", query="bus")) == ToolCall("search", {"query": "bus"})


def test_a_tool_call_with_no_args():
    assert parse_reply({"tool": "now", "args": {}}) == ToolCall("now", {})


def test_a_tool_name_is_not_checked_here_so_an_unknown_one_still_parses():
    assert isinstance(parse_reply(call("no-such-tool")), ToolCall)


def test_a_final_answer():
    assert parse_reply(final("22:15", 0, 2)) == Final("22:15", [0, 2])


def test_a_final_answer_may_have_empty_evidence():
    assert parse_reply(final("trust me")) == Final("trust me", [])


def test_key_order_does_not_matter():
    assert parse_reply({"args": {}, "tool": "now"}) == ToolCall("now", {})
    assert parse_reply({"final": {"evidence": [], "answer": "x"}}) == Final("x", [])


# Bad replies


@pytest.mark.parametrize("reply", [None, [], "search", 5, 1.5, True, ("tool", "args")])
def test_a_reply_that_is_not_an_object_is_bad(reply):
    assert isinstance(parse_reply(reply), BadReply)


@pytest.mark.parametrize(
    "reply",
    [
        {},
        {"tool": "search"},
        {"args": {}},
        {"tool": "search", "args": {}, "extra": 1},
        {"final": {"answer": "x", "evidence": []}, "tool": "search"},
        {"tool": "search", "args": {}, "final": {"answer": "x", "evidence": []}},
        {"final": {"answer": "x", "evidence": []}, "extra": 1},
        {"answer": "x", "evidence": []},
        {"Tool": "search", "Args": {}},
    ],
)
def test_wrong_or_extra_or_missing_top_level_keys_are_bad(reply):
    assert isinstance(parse_reply(reply), BadReply)


@pytest.mark.parametrize("tool", [None, 5, ["search"], {"name": "search"}, b"search"])
def test_a_tool_name_that_is_not_a_string_is_bad(tool):
    assert isinstance(parse_reply({"tool": tool, "args": {}}), BadReply)


@pytest.mark.parametrize("args", [None, [], "query=bus", 5, [("query", "bus")]])
def test_args_that_are_not_an_object_are_bad(args):
    assert isinstance(parse_reply({"tool": "search", "args": args}), BadReply)


@pytest.mark.parametrize(
    "inner",
    [
        None,
        [],
        "x",
        {},
        {"answer": "x"},
        {"evidence": []},
        {"answer": "x", "evidence": [], "extra": 1},
    ],
)
def test_a_final_with_the_wrong_keys_is_bad(inner):
    assert isinstance(parse_reply({"final": inner}), BadReply)


@pytest.mark.parametrize("answer", [None, 5, ["x"], b"x"])
def test_an_answer_that_is_not_a_string_is_bad(answer):
    assert isinstance(parse_reply({"final": {"answer": answer, "evidence": []}}), BadReply)


@pytest.mark.parametrize(
    "evidence",
    [None, 0, "0", (0,), {0}, {"0": 0}, [True], [False], [0.0], [1.0], ["1"], [None], [[0]], [0, True]],
)
def test_evidence_must_be_a_list_of_real_ints(evidence):
    assert isinstance(parse_reply({"final": {"answer": "x", "evidence": evidence}}), BadReply)


def test_negative_and_out_of_range_indexes_still_parse_because_they_are_ints():
    # Whether an index names a real, ok step is decided later, when verifying the answer.
    assert parse_reply(final("x", -1, 99)) == Final("x", [-1, 99])


def test_the_reason_describes_the_problem_but_never_repeats_the_reply():
    reply = {"tool": "pay", "args": {}, "secret": "hunter2-do-not-echo"}

    reason = parse_reply(reply).reason

    assert "hunter2" not in reason
    assert reason
