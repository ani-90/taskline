"""Stop, the step budget, trimming inside a run, and a model that fails."""

import pytest

from helpers import ScriptedModel, Spy, call, final, observation
from pipeline_helpers import search_tool
from taskline import AgentConfig, run_agent
from taskline.context import TRIMMED


class StopAfter:
    """should_stop that says False `n` times and then True; remembers how often it was asked."""

    def __init__(self, n):
        self.n = n
        self.asked = 0

    def __call__(self):
        self.asked += 1
        return self.asked > self.n


def distinct_calls(count):
    return [call("search", query=f"page {n}") for n in range(count)]


# should_stop


def test_a_stop_ends_the_run_before_the_next_model_call():
    model = ScriptedModel(distinct_calls(10))
    stop = StopAfter(2)

    outcome = run_agent(model, [search_tool()], "task", should_stop=stop)

    assert (outcome["status"], outcome["reason"]) == ("stopped", "stopped")
    assert outcome["model_calls"] == 2
    assert len(model.calls) == 2
    assert len(outcome["steps"]) == 2
    assert outcome["answer"] is None


def test_a_stop_before_the_first_call_means_the_model_is_never_called():
    model = ScriptedModel([final("x")])

    outcome = run_agent(model, [], "task", should_stop=lambda: True)

    assert model.calls == []
    assert outcome["model_calls"] == 0
    assert (outcome["status"], outcome["reason"]) == ("stopped", "stopped")


def test_should_stop_is_asked_once_before_every_model_call():
    stop = StopAfter(99)
    model = ScriptedModel([*distinct_calls(3), final("x", 0)])

    run_agent(model, [search_tool()], "task", should_stop=stop)

    assert stop.asked == len(model.calls) == 4


def test_should_stop_is_not_asked_again_once_the_budget_is_spent():
    stop = StopAfter(99)

    run_agent(ScriptedModel(distinct_calls(10)), [search_tool()], "task",
              config=AgentConfig(max_steps=3), should_stop=stop)

    assert stop.asked == 3


def test_a_run_with_no_should_stop_just_runs():
    outcome = run_agent(ScriptedModel([final("x")]), [], "task")

    assert outcome["status"] == "unverified"


def test_an_exception_from_should_stop_is_not_swallowed():
    def broken():
        raise RuntimeError("heartbeat failed")

    with pytest.raises(RuntimeError, match="heartbeat failed"):
        run_agent(ScriptedModel([final("x")]), [], "task", should_stop=broken)


# The step budget


def test_the_model_is_called_at_most_max_steps_times():
    model = ScriptedModel(distinct_calls(10))

    outcome = run_agent(model, [search_tool()], "task", config=AgentConfig(max_steps=3))

    assert (outcome["status"], outcome["reason"]) == ("partial", "step_budget")
    assert outcome["model_calls"] == len(model.calls) == 3
    assert outcome["answer"] is None
    assert len(outcome["steps"]) == 3


def test_a_final_answer_on_the_very_last_allowed_call_still_counts():
    model = ScriptedModel([call("search", query="a"), final("done", 0)])

    outcome = run_agent(model, [search_tool()], "task", config=AgentConfig(max_steps=2))

    assert outcome["status"] == "completed"
    assert outcome["model_calls"] == 2


def test_a_budget_of_zero_never_calls_the_model():
    model = ScriptedModel([final("x")])

    outcome = run_agent(model, [], "task", config=AgentConfig(max_steps=0))

    assert model.calls == []
    assert (outcome["status"], outcome["reason"], outcome["model_calls"]) == ("partial", "step_budget", 0)


def test_the_default_budget_is_twenty_model_calls():
    model = ScriptedModel(distinct_calls(30))

    outcome = run_agent(model, [search_tool()], "task")

    assert outcome["model_calls"] == 20
    assert outcome["reason"] == "step_budget"


def test_bad_replies_use_up_the_budget_too():
    model = ScriptedModel(["words"] * 10)
    config = AgentConfig(max_steps=4, max_invalid_replies=99)

    outcome = run_agent(model, [], "task", config=config)

    assert (outcome["status"], outcome["reason"], outcome["model_calls"]) == ("partial", "step_budget", 4)


# A model that fails


def test_an_exception_from_the_model_is_not_caught():
    def broken_model(messages):
        raise RuntimeError("the API is down")

    with pytest.raises(RuntimeError, match="the API is down"):
        run_agent(broken_model, [], "task")


def test_an_exception_from_the_model_after_some_steps_is_not_caught_either():
    replies = iter([call("search", query="a")])

    def model(messages):
        try:
            return next(replies)
        except StopIteration:
            raise ConnectionError("lost the connection") from None

    with pytest.raises(ConnectionError):
        run_agent(model, [search_tool()], "task")


# Trimming inside a run


def test_old_tool_results_are_trimmed_before_the_model_is_called_when_the_context_is_too_big():
    big = "x" * 3000
    model = ScriptedModel([call("search", query="a"), call("search", query="b"), final("done", 1)])

    outcome = run_agent(
        model, [search_tool(Spy(big))], "task", config=AgentConfig(max_context_chars=4000)
    )

    third_call = model.calls[2]
    tool_messages = [m["content"] for m in third_call if m["role"] == "tool"]
    assert tool_messages[0] == TRIMMED  # the oldest result was cut
    assert big in tool_messages[1]  # the newest is kept whole
    assert outcome["status"] == "completed"


def test_nothing_is_trimmed_when_the_context_fits():
    big = "x" * 3000
    model = ScriptedModel([call("search", query="a"), call("search", query="b"), final("done", 1)])

    run_agent(model, [search_tool(Spy(big))], "task", config=AgentConfig(max_context_chars=100_000))

    assert all(TRIMMED not in m["content"] for m in model.calls[2])


def test_the_model_is_still_called_when_the_newest_result_alone_is_too_big():
    model = ScriptedModel([call("search", query="a"), final("done", 0)])

    outcome = run_agent(
        model, [search_tool(Spy("y" * 9000))], "task", config=AgentConfig(max_context_chars=500)
    )

    assert len(model.calls) == 2
    assert outcome["status"] == "completed"
    assert "y" * 9000 in model.calls[1][3]["content"]


def test_trimming_never_touches_the_system_user_or_assistant_messages():
    big = "x" * 3000
    replies = [call("search", query=str(n)) for n in range(4)] + [final("done", 3)]
    model = ScriptedModel(replies)

    run_agent(model, [search_tool(Spy(big))], "the original task",
              config=AgentConfig(max_context_chars=1000))

    last = model.calls[-1]
    assert last[1]["content"] == "the original task"
    assert last[0]["content"] == model.calls[0][0]["content"]
    assert all(m["content"] != TRIMMED for m in last if m["role"] != "tool")
    assert sum(m["role"] == "assistant" for m in last) == 4  # none removed


def test_a_trimmed_result_stays_trimmed_on_later_calls():
    big = "x" * 3000
    replies = [call("search", query=str(n)) for n in range(3)] + [final("done", 2)]
    model = ScriptedModel(replies)

    run_agent(model, [search_tool(Spy(big))], "task", config=AgentConfig(max_context_chars=4000))

    first_tool_message = [m for m in model.calls[-1] if m["role"] == "tool"][0]
    assert first_tool_message["content"] == TRIMMED
