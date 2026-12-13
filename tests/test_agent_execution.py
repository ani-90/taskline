"""Row 8: a tool that raises, a tool that is flaky, a tool that returns junk."""

import pytest

from helpers import Spy
from pipeline_helpers import error_of, make_pipeline, oks, search, search_tool
from taskline import Tool, Transient
from taskline.execution import call_tool


def run(spy, **config):
    pipeline = make_pipeline([search_tool(spy)], **config)
    return pipeline, pipeline.tool_call(search())


# An ordinary exception


def test_a_tool_that_raises_is_a_tool_error_not_a_crash():
    pipeline, turn = run(Spy(ValueError("no such seat")))

    assert turn.observation == {"ok": False, "error": "tool_error: ValueError: no such seat"}
    assert oks(pipeline) == [False]


def test_an_exception_with_no_message_still_says_what_it_was():
    _, turn = run(Spy(KeyError()))

    assert error_of(turn) == "tool_error: KeyError"


def test_an_ordinary_exception_is_not_retried():
    spy = Spy(RuntimeError("down"))

    run(spy, transient_retries=5)

    assert len(spy.calls) == 1


def test_the_run_goes_on_after_a_tool_error():
    spy = Spy(RuntimeError("down"), "recovered")
    pipeline = make_pipeline([search_tool(spy)])

    first = pipeline.tool_call(search("a"))
    second = pipeline.tool_call(search("b"))

    assert error_of(first).startswith("tool_error")
    assert second.observation == {"ok": True, "result": "recovered"}


# Transient errors


def test_a_transient_error_is_retried_at_once_and_can_recover():
    spy = Spy(Transient("busy"), Transient("busy"), "found")

    pipeline, turn = run(spy, transient_retries=2)

    assert turn.observation == {"ok": True, "result": "found"}
    assert len(spy.calls) == 3
    assert oks(pipeline) == [True]  # one step, however many tries it took


def test_a_transient_error_that_never_clears_ends_as_a_tool_error_after_the_retries():
    spy = Spy(Transient("busy"))  # raises every time

    pipeline, turn = run(spy, transient_retries=2)

    assert len(spy.calls) == 3  # the first try and two retries
    assert error_of(turn) == "tool_error: Transient: busy"
    assert oks(pipeline) == [False]


def test_with_no_retries_a_transient_error_is_tried_once():
    spy = Spy(Transient("busy"))

    run(spy, transient_retries=0)

    assert len(spy.calls) == 1


@pytest.mark.parametrize("retries", [1, 3, 5])
def test_the_number_of_retries_is_the_configured_one(retries):
    spy = Spy(Transient("busy"))

    run(spy, transient_retries=retries)

    assert len(spy.calls) == retries + 1


def test_a_transient_error_is_retried_without_a_second_step():
    spy = Spy(Transient("busy"), "found")

    pipeline, _ = run(spy, transient_retries=2)

    assert len(pipeline.steps) == 1


# Results JSON cannot hold


@pytest.mark.parametrize("result", [{1, 2}, object(), b"bytes", lambda: 1])
def test_a_result_json_cannot_encode_is_a_tool_error(result):
    pipeline, turn = run(Spy(result))

    assert error_of(turn).startswith("tool_error")
    assert oks(pipeline) == [False]


def test_a_circular_result_is_a_tool_error():
    loop = []
    loop.append(loop)

    _, turn = run(Spy(loop))

    assert error_of(turn).startswith("tool_error")


@pytest.mark.parametrize("result", [None, 0, "", [], {}, [1, "a", None, {"k": [2.5]}], True])
def test_every_json_value_is_a_fine_result(result):
    _, turn = run(Spy(result))

    assert turn.observation == {"ok": True, "result": result}


# call_tool on its own


def test_call_tool_passes_the_args_as_keywords():
    spy = Spy("ok")

    call_tool(Tool("t", spy, {"a": int}), {"a": 1}, transient_retries=0)

    assert spy.calls == [{"a": 1}]


def test_call_tool_lets_other_exceptions_through():
    with pytest.raises(ZeroDivisionError):
        call_tool(Tool("t", lambda: 1 / 0), {}, transient_retries=3)


def test_an_exception_whose_own_text_cannot_be_read_is_still_a_tool_error():
    class Unprintable(Exception):
        def __str__(self):
            raise RuntimeError("cannot print me")

    pipeline, turn = run(Spy(Unprintable()))
    assert turn.observation["ok"] is False
    assert error_of(turn).startswith("tool_error: Unprintable")
    assert oks(pipeline) == [False]
