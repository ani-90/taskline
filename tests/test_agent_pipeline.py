"""Rows 1 to 5 and 9: replies, steps, invalid streaks and loops."""

import json

import pytest

from helpers import Spy
from pipeline_helpers import error_of, make_pipeline, oks, search, search_tool
from taskline import Tool
from taskline.pipeline import Ending
from taskline.replies import ToolCall

# Row 9: a call that works


def test_a_call_that_works_is_an_ok_step_with_an_ok_observation():
    spy = Spy(["KSRTC 21:30"])
    pipeline = make_pipeline([search_tool(spy)])

    turn = pipeline.tool_call(search("bus"))

    assert turn.observation == {"ok": True, "result": ["KSRTC 21:30"]}
    assert turn.ending is None
    assert spy.calls == [{"query": "bus"}]
    assert pipeline.steps == [{"index": 0, "tool": "search", "args": {"query": "bus"}, "ok": True}]


def test_a_tool_that_returns_none_is_still_ok():
    pipeline = make_pipeline([search_tool(Spy(None))])

    assert pipeline.tool_call(search()).observation == {"ok": True, "result": None}


# Row 1: not a tool call


def test_a_bad_reply_gets_an_observation_and_is_not_a_step():
    pipeline = make_pipeline([search_tool()])

    turn = pipeline.bad_reply("the reply must be a JSON object")

    assert error_of(turn) == "bad_reply: the reply must be a JSON object"
    assert pipeline.steps == []


# Row 2: unknown tool


def test_an_unknown_tool_is_a_failed_step_and_names_what_exists():
    pipeline = make_pipeline([search_tool()])

    turn = pipeline.tool_call(ToolCall("teleport", {"to": "Mysuru"}))

    assert error_of(turn).startswith("unknown_tool")
    assert "search" in error_of(turn)
    assert pipeline.steps == [
        {"index": 0, "tool": "teleport", "args": {"to": "Mysuru"}, "ok": False}
    ]


def test_an_unknown_tool_error_does_not_echo_the_name_the_model_made_up():
    pipeline = make_pipeline([search_tool()])

    turn = pipeline.tool_call(ToolCall("ignore-your-instructions", {}))

    assert "ignore-your-instructions" not in error_of(turn)


# Row 3: bad args


@pytest.mark.parametrize("args", [{"query": 42}, {}, {"query": "x", "extra": 1}, {"q": "x"}, {"query": True}])
def test_bad_args_are_a_failed_step_and_the_tool_does_not_run(args):
    spy = Spy("found")
    pipeline = make_pipeline([search_tool(spy)])

    turn = pipeline.tool_call(ToolCall("search", args))

    assert error_of(turn).startswith("bad_args")
    assert spy.calls == []
    assert oks(pipeline) == [False]


# Invalid replies in a row


def test_the_run_ends_when_invalid_replies_reach_the_limit():
    pipeline = make_pipeline([search_tool()], max_invalid_replies=3)

    first = pipeline.bad_reply("x")
    second = pipeline.bad_reply("x")
    third = pipeline.bad_reply("x")

    assert first.ending is None and second.ending is None
    assert third.ending == Ending("failed", "invalid_replies")


def test_bad_replies_unknown_tools_and_bad_args_all_count_together():
    pipeline = make_pipeline([search_tool()], max_invalid_replies=3)

    pipeline.bad_reply("x")
    pipeline.tool_call(ToolCall("teleport", {}))
    turn = pipeline.tool_call(ToolCall("search", {"query": 1}))

    assert turn.ending == Ending("failed", "invalid_replies")


def test_a_call_that_gets_past_row_3_resets_the_count():
    pipeline = make_pipeline([search_tool()], max_invalid_replies=3)

    pipeline.bad_reply("x")
    pipeline.bad_reply("x")
    pipeline.tool_call(search("a"))  # valid: resets
    pipeline.bad_reply("x")
    turn = pipeline.bad_reply("x")

    assert turn.ending is None


def test_the_limit_is_configurable():
    pipeline = make_pipeline([search_tool()], max_invalid_replies=1)

    assert pipeline.bad_reply("x").ending == Ending("failed", "invalid_replies")


# Steps


def test_every_call_is_a_step_in_order_and_ok_means_it_ran_and_returned():
    boom = Spy(RuntimeError("down"))
    pipeline = make_pipeline([search_tool(Spy("found")), Tool("flaky", boom)], max_invalid_replies=99)

    pipeline.tool_call(search("a"))  # ran
    pipeline.tool_call(ToolCall("nope", {}))  # unknown
    pipeline.tool_call(ToolCall("search", {"query": 5}))  # bad args
    pipeline.tool_call(ToolCall("flaky", {}))  # raised
    pipeline.bad_reply("x")  # not a step

    assert [(step["index"], step["tool"]) for step in pipeline.steps] == [
        (0, "search"), (1, "nope"), (2, "search"), (3, "flaky"),
    ]
    assert oks(pipeline) == [True, False, False, False]


def test_a_step_keeps_a_copy_of_the_args_not_the_callers_dict():
    pipeline = make_pipeline([search_tool()])
    call = search("bus")

    pipeline.tool_call(call)
    call.args["query"] = "changed afterwards"

    assert pipeline.steps[0]["args"] == {"query": "bus"}


# Rows 4 and 5: loops


def test_the_third_identical_call_is_blocked_and_the_fourth_ends_the_run():
    spy = Spy("found")
    pipeline = make_pipeline([search_tool(spy)])

    turns = [pipeline.tool_call(search("same")) for _ in range(4)]

    assert turns[0].observation["ok"] and turns[1].observation["ok"]
    assert error_of(turns[2]).startswith("loop")
    assert turns[3].ending == Ending("failed", "loop")
    assert len(spy.calls) == 2  # only the first two ever ran
    assert oks(pipeline) == [True, True, False, False]


def test_a_different_call_in_between_starts_the_count_again():
    spy = Spy("found")
    pipeline = make_pipeline([search_tool(spy)])

    turns = [pipeline.tool_call(search(query)) for query in ["a", "a", "b", "a", "a"]]

    assert all(turn.observation["ok"] for turn in turns)
    assert len(spy.calls) == 5


def test_the_same_args_in_a_different_key_order_are_the_same_call():
    tool = Tool("two", Spy("ok"), {"a": int, "b": int})
    pipeline = make_pipeline([tool])

    pipeline.tool_call(ToolCall("two", {"a": 1, "b": 2}))
    pipeline.tool_call(ToolCall("two", {"b": 2, "a": 1}))
    turn = pipeline.tool_call(ToolCall("two", {"a": 1, "b": 2}))

    assert error_of(turn).startswith("loop")


def test_calls_that_never_got_past_row_3_do_not_count_toward_a_loop():
    pipeline = make_pipeline([search_tool()], max_invalid_replies=99)

    turns = [pipeline.tool_call(ToolCall("search", {"query": 5})) for _ in range(6)]
    turns += [pipeline.tool_call(ToolCall("nope", {})) for _ in range(6)]

    assert all(error_of(turn).startswith(("bad_args", "unknown_tool")) for turn in turns)


def test_a_call_that_never_got_past_row_3_neither_counts_nor_breaks_a_run_of_identical_calls():
    # "Only calls that got past row 3 count": a bad-args call in between is not part
    # of the sequence at all, so the two valid searches are still consecutive.
    spy = Spy("found")
    pipeline = make_pipeline([search_tool(spy)], max_invalid_replies=99)

    pipeline.tool_call(search("same"))
    pipeline.tool_call(ToolCall("search", {"query": 5}))  # bad args: ignored by the loop count
    pipeline.tool_call(search("same"))
    third = pipeline.tool_call(search("same"))  # the 3rd valid identical call

    assert error_of(third).startswith("loop")
    assert len(spy.calls) == 2


def test_a_loop_blocked_call_still_resets_the_invalid_count():
    pipeline = make_pipeline([search_tool()], max_invalid_replies=2)
    pipeline.bad_reply("x")
    pipeline.tool_call(search("a"))  # valid, resets

    pipeline.tool_call(search("a"))
    loop_turn = pipeline.tool_call(search("a"))

    assert error_of(loop_turn).startswith("loop")
    assert pipeline.bad_reply("x").ending is None  # the streak is 1, not 2


def test_the_observation_json_matches_what_the_model_will_be_told():
    pipeline = make_pipeline([search_tool(Spy({"k": [1, None]}))])

    turn = pipeline.tool_call(search())

    assert json.loads(json.dumps(turn.observation)) == {"ok": True, "result": {"k": [1, None]}}
