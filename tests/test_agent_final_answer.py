"""When is a final answer verified?"""

import pytest

from helpers import ScriptedModel, Spy, call, final, observation
from pipeline_helpers import search_tool
from taskline import run_agent


def run_with_steps(*step_replies, evidence=(), answer="the answer"):
    """Make the given tool calls, then give a final answer citing `evidence`."""
    model = ScriptedModel([*step_replies, final(answer, *evidence)])
    outcome = run_agent(model, [search_tool(Spy("found"))], "task")
    return outcome, model


GOOD = call("search", query="a")  # a step that is ok
BAD = call("search", query=5)  # a step that is not ok (bad args)


@pytest.mark.parametrize(
    ("steps", "evidence"),
    [
        ([GOOD], [0]),
        ([GOOD, GOOD], [0, 1]),
        ([GOOD, GOOD], [1]),
        ([GOOD], [0, 0]),  # citing the same step twice is fine
        ([GOOD, BAD, GOOD], [0, 2]),
    ],
)
def test_evidence_made_only_of_ok_steps_is_verified(steps, evidence):
    outcome, _ = run_with_steps(*steps, evidence=evidence)

    assert (outcome["status"], outcome["reason"]) == ("completed", "verified_answer")


@pytest.mark.parametrize(
    ("steps", "evidence"),
    [
        ([GOOD], []),  # nothing cited
        ([], []),
        ([GOOD, BAD], [1]),  # step 1 exists but did not succeed
        ([GOOD, BAD], [0, 1]),  # one good, one bad
        ([GOOD], [1]),  # no such step
        ([GOOD], [0, 5]),
        ([], [0]),  # no steps at all
        ([GOOD], [999]),
    ],
)
def test_anything_else_is_unverified(steps, evidence):
    outcome, _ = run_with_steps(*steps, evidence=evidence)

    assert (outcome["status"], outcome["reason"]) == ("unverified", "unverified")


@pytest.mark.parametrize("evidence", [[-1], [-2], [0, -1], [-1, -2]])
def test_a_negative_index_is_never_evidence_even_though_python_would_accept_it(evidence):
    # Both steps are ok, so a careless steps[-1] lookup would call this verified.
    outcome, _ = run_with_steps(GOOD, call("search", query="b"), evidence=evidence)

    assert (outcome["status"], outcome["reason"]) == ("unverified", "unverified")


def test_the_answer_is_returned_whether_or_not_it_is_verified():
    verified, _ = run_with_steps(GOOD, evidence=[0], answer="backed")
    unverified, _ = run_with_steps(GOOD, evidence=[], answer="unbacked")

    assert verified["answer"] == "backed"
    assert unverified["answer"] == "unbacked"


def test_a_final_answer_ends_the_run_with_the_steps_it_had():
    outcome, model = run_with_steps(GOOD, evidence=[0])

    assert outcome["model_calls"] == 2
    assert len(model.calls) == 2
    assert [step["ok"] for step in outcome["steps"]] == [True]


def test_an_empty_answer_string_is_still_an_answer():
    outcome, _ = run_with_steps(GOOD, evidence=[0], answer="")

    assert outcome["answer"] == ""
    assert outcome["status"] == "completed"


@pytest.mark.parametrize("evidence", [[True], [False], [0.0], ["0"], [None]])
def test_evidence_that_is_not_made_of_real_ints_is_a_bad_reply_not_a_final_answer(evidence):
    model = ScriptedModel(
        [call("search", query="a"), {"final": {"answer": "x", "evidence": evidence}}, final("x", 0)]
    )

    outcome = run_agent(model, [search_tool(Spy("found"))], "task")

    assert observation(model.calls[2])["error"].startswith("bad_reply")
    assert outcome["status"] == "completed"  # the later, well-formed answer is the one that counts
    assert outcome["model_calls"] == 3
