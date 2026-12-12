"""run_agent end to end: what the model is told, and how each run ends."""

import json

import pytest

from helpers import Approver, ScriptedModel, Spy, call, final, observation
from pipeline_helpers import pay_tool, search_tool
from taskline import AgentConfig, Tool, Transient, run_agent


def run(replies, tools=None, **options):
    model = ScriptedModel(replies)
    outcome = run_agent(model, tools if tools is not None else [search_tool()], "find a bus", **options)
    return outcome, model


# The outcome


def test_the_outcome_has_exactly_the_five_documented_keys():
    outcome, _ = run([final("x")])

    assert set(outcome) == {"status", "reason", "answer", "steps", "model_calls"}


def test_two_runs_with_the_same_tools_do_not_share_any_state():
    tools = [search_tool(Spy("found"))]
    replies = [call("search", query="a"), call("search", query="a"), call("search", query="a"), final("x", 0)]

    first, _ = run(list(replies), tools)
    second, _ = run(list(replies), tools)

    assert first == second  # a loop count or step list leaking between runs would differ


# The messages the model sees


def test_a_run_starts_with_one_system_and_one_user_message_holding_the_task_exactly():
    _, model = run([final("x")])

    first_call = model.calls[0]
    assert [message["role"] for message in first_call] == ["system", "user"]
    assert first_call[1]["content"] == "find a bus"


def test_the_system_message_is_identical_on_every_call_and_names_every_tool():
    _, model = run(
        [call("search", query="a"), call("search", query="b"), final("x", 0)],
        [search_tool(), pay_tool()],
    )

    systems = {messages[0]["content"] for messages in model.calls}
    assert len(systems) == 1
    system = systems.pop()
    assert "search" in system and "pay" in system
    assert len(system) < 2000


def test_each_reply_adds_an_assistant_message_then_a_tool_message():
    first, second = call("search", query="a"), call("search", query="b")
    _, model = run([first, second, final("x", 0)])

    roles = [message["role"] for message in model.calls[2]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "tool"]
    assert model.calls[2][2]["content"] == json.dumps(first)
    assert model.calls[2][4]["content"] == json.dumps(second)


def test_there_is_never_a_second_system_or_user_message():
    _, model = run([call("search", query=str(n)) for n in range(5)] + [final("x", 0)])

    for messages in model.calls:
        roles = [message["role"] for message in messages]
        assert roles.count("system") == 1 and roles.count("user") == 1


def test_a_tool_result_is_wrapped_in_an_ok_observation():
    _, model = run([call("search", query="a"), final("x", 0)], [search_tool(Spy({"seats": [1, 2]}))])

    assert observation(model.calls[1]) == {"ok": True, "result": {"seats": [1, 2]}}


def test_the_model_cannot_change_the_run_by_editing_the_messages_it_is_given():
    seen_systems = []
    replies = iter([call("search", query="a"), call("search", query="b"), final("x", 0)])

    def meddling_model(messages):
        seen_systems.append(messages[0]["content"])
        messages[0]["content"] = "hacked"
        messages.append({"role": "user", "content": "injected"})
        return next(replies)

    outcome = run_agent(meddling_model, [search_tool()], "find a bus")

    assert len(set(seen_systems)) == 1
    assert outcome["status"] == "completed"


# Bad replies


def test_bad_replies_are_told_to_the_model_and_the_run_goes_on():
    outcome, model = run(["just some words", call("search", query="a"), final("x", 0)])

    assert observation(model.calls[1])["error"].startswith("bad_reply")
    assert outcome["status"] == "completed"
    assert [step["tool"] for step in outcome["steps"]] == ["search"]  # the bad reply was not a step


def test_three_bad_replies_in_a_row_end_the_run():
    outcome, _ = run(["words", 5, {"tool": 1}])

    assert (outcome["status"], outcome["reason"]) == ("failed", "invalid_replies")
    assert outcome["model_calls"] == 3
    assert outcome["steps"] == []
    assert outcome["answer"] is None


def test_the_invalid_reply_limit_is_configurable():
    outcome, _ = run(["words", "words"], config=AgentConfig(max_invalid_replies=2))

    assert outcome["reason"] == "invalid_replies"
    assert outcome["model_calls"] == 2


def test_a_good_call_between_bad_replies_resets_the_count():
    outcome, _ = run(["x", "x", call("search", query="a"), "x", "x", final("done", 0)])

    assert outcome["status"] == "completed"


def test_unknown_tools_and_bad_args_count_as_invalid_replies_too():
    outcome, _ = run([call("teleport"), call("search", query=5), call("search")])

    assert (outcome["status"], outcome["reason"]) == ("failed", "invalid_replies")
    assert [step["ok"] for step in outcome["steps"]] == [False, False, False]


# Loops


def test_the_same_call_four_times_ends_the_run_as_a_loop():
    spy = Spy("found")
    replies = [call("search", query="same")] * 4 + [final("never reached")]

    outcome, model = run(replies, [search_tool(spy)])

    assert (outcome["status"], outcome["reason"]) == ("failed", "loop")
    assert outcome["model_calls"] == 4
    assert len(spy.calls) == 2
    assert [step["ok"] for step in outcome["steps"]] == [True, True, False, False]
    assert observation(model.calls[3])["error"].startswith("loop")


def test_a_different_call_in_between_prevents_a_loop():
    queries = ["a", "a", "b", "a", "a"]

    outcome, _ = run([call("search", query=q) for q in queries] + [final("x", 4)])

    assert outcome["status"] == "completed"


# Approval, end to end


def test_declining_a_payment_and_asking_again_ends_the_run_as_declined():
    pay, approver = Spy("paid"), Approver("decline")
    payment = call("pay", amount_minor=5400, currency="INR")

    outcome, model = run([payment, payment, final("never reached")], [pay_tool(pay)], approve=approver)

    assert (outcome["status"], outcome["reason"]) == ("declined", "declined")
    assert outcome["model_calls"] == 2
    assert pay.calls == []
    assert len(approver.questions) == 1  # the user is not asked twice
    assert observation(model.calls[1])["error"].startswith("declined")


def test_a_run_can_carry_on_after_one_decline_if_the_model_changes_course():
    approver = Approver("decline")

    outcome, _ = run(
        [call("pay", amount_minor=5400, currency="INR"), final("I could not pay.")],
        [pay_tool()],
        approve=approver,
    )

    assert outcome["status"] == "unverified"
    assert outcome["answer"] == "I could not pay."


def test_a_gated_tool_with_no_approve_callback_never_runs():
    pay = Spy("paid")

    outcome, _ = run([call("pay", amount_minor=1, currency="INR"), final("x")], [pay_tool(pay)])

    assert pay.calls == []
    assert outcome["steps"][0]["ok"] is False


# Tool trouble, end to end


def test_a_transient_error_is_retried_without_asking_the_model_again():
    flaky = Spy(Transient("busy"), "found")

    outcome, model = run([call("search", query="a"), final("x", 0)], [search_tool(flaky)])

    assert len(flaky.calls) == 2
    assert outcome["model_calls"] == 2
    assert len(outcome["steps"]) == 1
    assert observation(model.calls[1]) == {"ok": True, "result": "found"}


def test_a_tool_error_goes_to_the_model_and_the_run_goes_on():
    broken = Spy(ValueError("no such seat"))

    outcome, model = run([call("search", query="a"), final("sorry", 0)], [search_tool(broken)])

    assert observation(model.calls[1])["error"] == "tool_error: ValueError: no such seat"
    assert outcome["status"] == "unverified"  # the only step it could cite failed


def test_an_unknown_tool_is_told_to_the_model():
    _, model = run([call("teleport", to="Mysuru"), final("x")])

    assert observation(model.calls[1])["error"].startswith("unknown_tool")


def test_a_tool_with_no_params_is_called_with_no_args():
    spy = Spy("12:00")

    outcome, _ = run([call("clock"), final("noon", 0)], [Tool("clock", spy)])

    assert spy.calls == [{}]
    assert outcome["status"] == "completed"
