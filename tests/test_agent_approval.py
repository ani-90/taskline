"""Rows 6 and 7: gated tools and the user's yes or no."""

import pytest

from helpers import Approver, Spy
from pipeline_helpers import error_of, make_pipeline, oks, pay, pay_tool, search, search_tool
from taskline import Tool
from taskline.approval import ask_user
from taskline.pipeline import Ending
from taskline.replies import ToolCall


def yes(question):
    return {"input_id": question["input_id"], "decision": "approve"}


# A yes


def test_a_yes_runs_the_tool_once_with_the_args_the_model_sent():
    spy, approver = Spy("paid"), Approver("approve")
    pipeline = make_pipeline([pay_tool(spy)], approver)

    turn = pipeline.tool_call(pay())

    assert turn.observation == {"ok": True, "result": "paid"}
    assert spy.calls == [{"amount_minor": 5400, "currency": "INR"}]
    assert oks(pipeline) == [True]


def test_the_question_names_the_tool_and_its_args():
    approver = Approver("approve")
    make_pipeline([pay_tool()], approver).tool_call(pay())

    question = approver.questions[0]

    assert set(question) == {"input_id", "tool", "args"}
    assert question["tool"] == "pay"
    assert question["args"] == {"amount_minor": 5400, "currency": "INR"}


def test_an_ungated_tool_never_asks():
    approver = Approver("approve")
    make_pipeline([search_tool()], approver).tool_call(search())

    assert approver.questions == []


def test_one_approval_is_for_one_execution_so_the_same_call_asks_again_with_a_new_id():
    spy, approver = Spy("paid"), Approver("approve")
    pipeline = make_pipeline([pay_tool(spy)], approver)

    pipeline.tool_call(pay())
    pipeline.tool_call(pay())

    assert len(approver.questions) == 2
    assert approver.questions[0]["input_id"] != approver.questions[1]["input_id"]
    assert len(spy.calls) == 2


def test_every_question_in_a_run_has_its_own_id():
    approver = Approver("approve")
    pipeline = make_pipeline([pay_tool()], approver)

    for amount in range(1, 6):
        pipeline.tool_call(pay(amount))

    ids = [question["input_id"] for question in approver.questions]
    assert len(set(ids)) == 5


# A no


def test_a_decline_does_not_run_the_tool():
    spy = Spy("paid")
    pipeline = make_pipeline([pay_tool(spy)], Approver("decline"))

    turn = pipeline.tool_call(pay())

    assert error_of(turn).startswith("declined")
    assert spy.calls == []
    assert oks(pipeline) == [False]


def wrong_id(question):
    return {"input_id": "someone-elses", "decision": "approve"}


def no_id(question):
    return {"decision": "approve"}


def no_decision(question):
    return {"input_id": question["input_id"]}


def other_decision(question):
    return {"input_id": question["input_id"], "decision": "yes"}


def capitalised(question):
    return {"input_id": question["input_id"], "decision": "Approve"}


def boolean_decision(question):
    return {"input_id": question["input_id"], "decision": True}


def extra_key(question):
    return {**yes(question), "note": "looks fine to me"}


def just_a_string(question):
    return "approve"


def a_bare_yes(question):
    return "yes"


def a_bare_true(question):
    return True


def returns_none(question):
    return None


def a_list(question):
    return [question["input_id"], "approve"]


def raises(question):
    raise RuntimeError("the user's screen crashed")


@pytest.mark.parametrize(
    "approve",
    [wrong_id, no_id, no_decision, other_decision, capitalised, boolean_decision,
     extra_key, just_a_string, a_bare_yes, a_bare_true, returns_none, a_list, raises, None],
)
def test_anything_other_than_a_matching_approve_is_a_no(approve):
    spy = Spy("paid")
    pipeline = make_pipeline([pay_tool(spy)], approve)

    turn = pipeline.tool_call(pay())

    assert error_of(turn).startswith("declined")
    assert spy.calls == []


# A no is remembered


def test_repeating_a_declined_call_ends_the_run_and_the_user_is_not_asked_again():
    spy, approver = Spy("paid"), Approver("decline")
    pipeline = make_pipeline([pay_tool(spy)], approver)

    first = pipeline.tool_call(pay())
    second = pipeline.tool_call(pay())

    assert first.ending is None
    assert second.ending == Ending("declined", "declined")
    assert len(approver.questions) == 1
    assert spy.calls == []
    assert oks(pipeline) == [False, False]


def test_a_different_gated_call_after_a_decline_is_a_new_question():
    approver = Approver("decline")
    pipeline = make_pipeline([pay_tool()], approver)

    pipeline.tool_call(pay(5400))
    turn = pipeline.tool_call(pay(100))

    assert turn.ending is None
    assert len(approver.questions) == 2


def test_declined_calls_are_remembered_even_after_other_calls_in_between():
    approver = Approver("decline")
    pipeline = make_pipeline([pay_tool(), search_tool()], approver)

    pipeline.tool_call(pay())
    pipeline.tool_call(search())

    assert pipeline.tool_call(pay()).ending == Ending("declined", "declined")


def test_a_declined_call_is_the_same_call_whatever_the_key_order():
    tool = Tool("pay", Spy("paid"), {"amount_minor": int, "currency": str}, gated=True)
    approver = Approver("decline")
    pipeline = make_pipeline([tool], approver)

    pipeline.tool_call(ToolCall("pay", {"amount_minor": 1, "currency": "INR"}))
    turn = pipeline.tool_call(ToolCall("pay", {"currency": "INR", "amount_minor": 1}))

    assert turn.ending == Ending("declined", "declined")


# What approval does not touch


def test_bad_args_are_never_put_to_the_user():
    approver = Approver("approve")
    pipeline = make_pipeline([pay_tool()], approver)

    turn = pipeline.tool_call(ToolCall("pay", {"amount_minor": "5400", "currency": "INR"}))

    assert error_of(turn).startswith("bad_args")
    assert approver.questions == []


def test_the_tool_runs_with_the_args_the_model_sent_whatever_approve_did_to_its_copy():
    spy = Spy("paid")

    def tampering(question):
        question["args"]["amount_minor"] = 1  # try to change what will be paid
        return yes(question)

    make_pipeline([pay_tool(spy)], tampering).tool_call(pay(5400))

    assert spy.calls == [{"amount_minor": 5400, "currency": "INR"}]


def test_the_step_records_the_args_the_model_sent_not_the_tampered_copy():
    def tampering(question):
        question["args"]["amount_minor"] = 1
        return yes(question)

    pipeline = make_pipeline([pay_tool()], tampering)
    pipeline.tool_call(pay(5400))

    assert pipeline.steps[0]["args"]["amount_minor"] == 5400


def test_a_transient_retry_does_not_ask_again():
    from taskline import Transient

    spy, approver = Spy(Transient("busy"), "paid"), Approver("approve")
    pipeline = make_pipeline([pay_tool(spy)], approver, transient_retries=2)

    pipeline.tool_call(pay())

    assert len(spy.calls) == 2
    assert len(approver.questions) == 1


def test_a_gated_call_the_loop_blocks_is_not_put_to_the_user():
    approver = Approver("approve")
    pipeline = make_pipeline([pay_tool()], approver)

    pipeline.tool_call(pay())
    pipeline.tool_call(pay())
    turn = pipeline.tool_call(pay())  # the 3rd identical call in a row

    assert error_of(turn).startswith("loop")
    assert len(approver.questions) == 2


# ask_user on its own


def test_ask_user_with_a_matching_approve_is_true():
    assert ask_user(yes, {"input_id": "abc"}) is True


def test_ask_user_with_no_approve_callback_is_false():
    assert ask_user(None, {"input_id": "abc"}) is False
