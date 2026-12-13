"""secret_params: the value reaches the tool and nothing else we write."""

import json
import logging

from helpers import Approver, Spy
from pipeline_helpers import error_of, make_pipeline
from taskline import Tool
from taskline.redaction import REDACTED, redact_args, scrub_text
from taskline.replies import ToolCall

CODE = "483920"


def login_tool(spy, **options):
    return Tool("login", spy, {"user": str, "code": str}, secret_params=("code",), **options)


def login(code=CODE):
    return ToolCall("login", {"user": "asha", "code": code})


def everything_we_wrote(pipeline, turn):
    return json.dumps([pipeline.steps, turn.observation])


# The tool still gets the real value


def test_the_tool_receives_the_real_secret():
    spy = Spy("ok")

    make_pipeline([login_tool(spy)]).tool_call(login())

    assert spy.calls == [{"user": "asha", "code": CODE}]


# Steps


def test_the_step_shows_the_secret_as_redacted_and_other_args_as_they_are():
    pipeline = make_pipeline([login_tool(Spy("ok"))])

    turn = pipeline.tool_call(login())

    assert pipeline.steps[0]["args"] == {"user": "asha", "code": REDACTED}
    assert CODE not in everything_we_wrote(pipeline, turn)


def test_a_step_with_bad_args_still_hides_the_secret():
    pipeline = make_pipeline([login_tool(Spy("ok"))])

    turn = pipeline.tool_call(ToolCall("login", {"user": 5, "code": CODE}))  # user has the wrong type

    assert pipeline.steps[0]["args"]["code"] == REDACTED
    assert CODE not in everything_we_wrote(pipeline, turn)


def test_redacting_does_not_change_the_callers_args():
    call = login()

    make_pipeline([login_tool(Spy("ok"))]).tool_call(call)

    assert call.args["code"] == CODE


# Errors that quote the secret


def test_an_error_that_quotes_the_secret_is_scrubbed():
    spy = Spy(ValueError(f"wrong one-time code {CODE} for asha"))
    pipeline = make_pipeline([login_tool(spy)])

    turn = pipeline.tool_call(login())

    assert error_of(turn) == f"tool_error: ValueError: wrong one-time code {REDACTED} for asha"
    assert CODE not in everything_we_wrote(pipeline, turn)


def test_a_secret_that_is_not_a_string_is_scrubbed_too():
    tool = Tool("login", Spy(ValueError("bad pin 4821")), {"pin": int}, secret_params=("pin",))
    pipeline = make_pipeline([tool])

    turn = pipeline.tool_call(ToolCall("login", {"pin": 4821}))

    assert "4821" not in error_of(turn)


def test_an_error_after_transient_retries_is_scrubbed_too():
    from taskline import Transient

    pipeline = make_pipeline([login_tool(Spy(Transient(f"busy, code {CODE}")))], transient_retries=1)

    turn = pipeline.tool_call(login())

    assert CODE not in error_of(turn)


def test_an_empty_secret_does_not_mangle_the_error_text():
    spy = Spy(ValueError("plain failure"))
    pipeline = make_pipeline([login_tool(spy)])

    turn = pipeline.tool_call(login(code=""))

    assert error_of(turn) == "tool_error: ValueError: plain failure"


def test_when_one_secret_contains_another_the_longer_one_is_scrubbed_whole():
    tool = Tool("t", print, {"a": str, "b": str}, secret_params=("a", "b"))

    text = scrub_text(tool, {"a": "1234", "b": "12"}, "leaked 1234 and 12")

    assert text == f"leaked {REDACTED} and {REDACTED}"


# The approval question


def test_the_approval_question_shows_the_secret_as_redacted_but_the_tool_still_gets_it():
    spy, approver = Spy("ok"), Approver("approve")
    pipeline = make_pipeline([login_tool(spy, gated=True)], approver)

    pipeline.tool_call(login())

    assert approver.questions[0]["args"] == {"user": "asha", "code": REDACTED}
    assert spy.calls == [{"user": "asha", "code": CODE}]


# Nothing printed or logged


def test_nothing_is_logged_or_printed_with_the_secret(caplog, capsys):
    caplog.set_level(logging.DEBUG)
    spy = Spy(ValueError(f"wrong code {CODE}"))
    pipeline = make_pipeline([login_tool(spy)])

    pipeline.tool_call(login())

    captured = capsys.readouterr()
    assert CODE not in caplog.text
    assert CODE not in captured.out + captured.err


# redact_args on its own


def test_redact_args_ignores_a_secret_name_the_call_did_not_send():
    tool = Tool("t", print, {"a": str}, secret_params=("missing",))

    assert redact_args(tool, {"a": "x"}) == {"a": "x"}


def test_redact_args_copies_deeply():
    tool = Tool("t", print, {"a": list}, secret_params=("b",))
    args = {"a": [1, 2]}

    safe = redact_args(tool, args)
    safe["a"].append(3)

    assert args == {"a": [1, 2]}


# An error that quotes the secret in an escaped form


def test_scrub_text_also_removes_the_secret_as_repr_and_json_write_it():
    tool = login_tool(Spy("x"))
    for secret in ("ab\ncd", "café", 'say "hi"', "it's", "tab\there"):
        args = {"user": "asha", "code": secret}
        for quoted in (secret, repr(secret), json.dumps(secret), json.dumps(secret, ensure_ascii=False)):
            scrubbed = scrub_text(tool, args, f"bad code {quoted} for asha")
            assert scrubbed.startswith("bad code ")
            assert scrubbed.endswith(" for asha")
            assert all(
                spelling not in scrubbed
                for spelling in (secret, repr(secret)[1:-1], json.dumps(secret)[1:-1])
                if spelling
            ), (secret, quoted, scrubbed)


def test_an_exception_that_quotes_the_secret_with_repr_is_scrubbed_before_the_model_sees_it():
    secret = "ab\ncd"
    spy = Spy(ValueError(f"wrong code {secret!r}"))
    pipeline = make_pipeline([login_tool(spy)])

    turn = pipeline.tool_call(login(secret))

    assert error_of(turn) == "tool_error: ValueError: wrong code '[redacted]'"
    assert secret not in everything_we_wrote(pipeline, turn)


def test_an_empty_secret_is_never_replaced_everywhere():
    tool = login_tool(Spy("x"))

    assert scrub_text(tool, {"user": "asha", "code": ""}, "nothing to hide") == "nothing to hide"
