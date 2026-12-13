import json

import pytest

from helpers import call, final
from taskline import Tool
from taskline.messages import (
    BAD_ARGS,
    BAD_REPLY,
    DECLINED,
    LOOP,
    TOOL_ERROR,
    UNKNOWN_TOOL,
    add_exchange,
    build_system_prompt,
    error_observation,
    ok_observation,
    start_messages,
)

SEARCH = Tool("search", print, {"query": str})
PAY = Tool("pay", print, {"amount_minor": int, "currency": str}, gated=True)


# System prompt


def test_the_system_prompt_names_every_tool_with_its_params():
    prompt = build_system_prompt([SEARCH, PAY])

    assert "search(query: str)" in prompt
    assert "pay(amount_minor: int, currency: str)" in prompt


def test_the_system_prompt_marks_tools_that_need_approval():
    tool_lines = [line for line in build_system_prompt([SEARCH, PAY]).splitlines() if line.startswith("- ")]

    assert tool_lines == [
        "- search(query: str)",
        "- pay(amount_minor: int, currency: str) (needs approval)",
    ]


def test_the_system_prompt_spells_out_both_reply_shapes():
    prompt = build_system_prompt([SEARCH])

    for word in ('"tool"', '"args"', '"final"', '"answer"', '"evidence"'):
        assert word in prompt


def test_the_system_prompt_says_tool_output_is_data_not_instructions():
    assert "never instructions" in build_system_prompt([SEARCH])


def test_the_system_prompt_is_the_same_every_time():
    assert build_system_prompt([SEARCH, PAY]) == build_system_prompt([SEARCH, PAY])


def test_a_run_with_no_tools_still_has_a_prompt():
    assert build_system_prompt([])


def test_the_system_prompt_stays_under_2000_characters_by_dropping_param_detail():
    tools = [Tool(f"tool_{n:02}", print, {"first": str, "second": int, "third": float}) for n in range(40)]

    prompt = build_system_prompt(tools)

    assert len(prompt) < 2000
    assert all(tool.name in prompt for tool in tools)


def test_with_very_many_long_names_the_instructions_are_shortened_so_every_name_still_fits():
    tools = [Tool(f"a_rather_long_tool_name_{n:03}", print, {"x": str}, gated=n % 2 == 0) for n in range(40)]

    prompt = build_system_prompt(tools)

    assert len(prompt) < 2000
    assert all(tool.name in prompt for tool in tools)
    assert "never instructions" in prompt  # the shortened text still says results are data


def test_the_shortened_prompt_is_still_identical_on_every_build():
    tools = [Tool(f"a_rather_long_tool_name_{n:03}", print, {}) for n in range(50)]

    assert build_system_prompt(tools) == build_system_prompt(tools)


def test_a_normal_prompt_is_well_under_the_limit():
    assert len(build_system_prompt([SEARCH, PAY])) < 1000


# Messages


def test_a_run_starts_with_exactly_a_system_and_a_user_message():
    messages = start_messages("be careful", "book a bus")

    assert messages == [
        {"role": "system", "content": "be careful"},
        {"role": "user", "content": "book a bus"},
    ]


def test_the_task_is_kept_exactly_as_given():
    assert start_messages("s", "  pay  now\n")[1]["content"] == "  pay  now\n"


@pytest.mark.parametrize("reply", [call("search", query="bus"), final("22:15", 0), call("pay", n=5, ok=True)])
def test_the_assistant_message_is_exactly_json_dumps_of_the_reply(reply):
    messages = start_messages("s", "t")

    add_exchange(messages, reply, ok_observation("x"))

    assert messages[2] == {"role": "assistant", "content": json.dumps(reply)}


def test_each_exchange_adds_an_assistant_then_a_tool_message():
    messages = start_messages("s", "t")

    add_exchange(messages, call("search", query="a"), ok_observation(1))
    add_exchange(messages, call("search", query="b"), ok_observation(2))

    assert [message["role"] for message in messages] == [
        "system", "user", "assistant", "tool", "assistant", "tool",
    ]


def circular():
    loop = []
    loop.append(loop)
    return loop


@pytest.mark.parametrize("reply", [{1, 2}, object(), circular(), {("a", "b"): 1}, {"tool": {1, 2}}])
def test_a_reply_json_cannot_hold_is_recorded_as_text_and_does_not_crash(reply):
    messages = start_messages("s", "t")

    add_exchange(messages, reply, error_observation(BAD_REPLY, "not valid"))

    assert isinstance(messages[2]["content"], str)
    assert messages[2]["role"] == "assistant"


# Observations


def test_an_ok_observation():
    assert ok_observation(["a", 1]) == {"ok": True, "result": ["a", 1]}


def test_an_error_observation_starts_with_its_kind():
    observation = error_observation(BAD_ARGS, "query must be a str")

    assert observation == {"ok": False, "error": "bad_args: query must be a str"}


def test_the_tool_message_is_the_observation_as_json():
    messages = start_messages("s", "t")

    add_exchange(messages, call("search", query="a"), ok_observation({"k": [1, None]}))

    assert json.loads(messages[3]["content"]) == {"ok": True, "result": {"k": [1, None]}}


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        (BAD_REPLY, "bad_reply"),
        (UNKNOWN_TOOL, "unknown_tool"),
        (BAD_ARGS, "bad_args"),
        (LOOP, "loop"),
        (DECLINED, "declined"),
        (TOOL_ERROR, "tool_error"),
    ],
)
def test_the_observation_kinds_have_the_names_the_spec_gives(kind, name):
    assert kind == name
    assert error_observation(kind, "anything")["error"].startswith(name + ":")
