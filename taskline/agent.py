"""run_agent: drive a model and its tools until the task is answered or the run must stop."""

import copy

from taskline.context import trim_context
from taskline.definitions import AgentConfig
from taskline.messages import add_exchange, build_system_prompt, start_messages
from taskline.pipeline import ToolPipeline
from taskline.replies import BadReply, Final, parse_reply


def run_agent(model, tools, task, *, config=None, approve=None, should_stop=None):
    """Run `task` and return the outcome dict.

    Exceptions from `model` (and from `should_stop`) are not caught here.
    """
    config = AgentConfig() if config is None else config
    pipeline = ToolPipeline(tools, config, approve)
    messages = start_messages(build_system_prompt(tools), task)  # built once: never changes
    model_calls = 0

    while model_calls < config.max_steps:
        if should_stop is not None and should_stop():
            return _outcome("stopped", "stopped", None, pipeline, model_calls)
        trim_context(messages, config.max_context_chars)
        # The model gets a copy, so nothing it does to its input can change our record.
        # Every message is a flat {"role": str, "content": str}, so a shallow copy of
        # each one is a full copy (deepcopy made long runs take minutes).
        reply = model([dict(message) for message in messages])
        model_calls += 1

        parsed = parse_reply(reply)
        if isinstance(parsed, Final):
            return _final_outcome(parsed, pipeline, model_calls)
        turn = _run_turn(pipeline, parsed)
        if turn.ending is not None:
            ending = turn.ending
            return _outcome(ending.status, ending.reason, None, pipeline, model_calls)
        add_exchange(messages, reply, turn.observation)

    return _outcome("partial", "step_budget", None, pipeline, model_calls)


def _run_turn(pipeline, parsed):
    if isinstance(parsed, BadReply):
        return pipeline.bad_reply(parsed.reason)
    return pipeline.tool_call(parsed)


def _final_outcome(final, pipeline, model_calls):
    if _is_verified(final.evidence, pipeline.steps):
        status, reason = "completed", "verified_answer"
    else:
        status, reason = "unverified", "unverified"
    return _outcome(status, reason, final.answer, pipeline, model_calls)


def _is_verified(evidence, steps):
    """Evidence is not empty and every number is the index of a step that is ok."""
    # The range check matters: steps[-1] would be the last step, not "no such step".
    return bool(evidence) and all(0 <= index < len(steps) and steps[index]["ok"] for index in evidence)


def _outcome(status, reason, answer, pipeline, model_calls):
    return {
        "status": status,
        "reason": reason,
        "answer": answer,
        "steps": copy.deepcopy(pipeline.steps),
        "model_calls": model_calls,
    }
