"""Decide what a model reply is: a tool call, a final answer, or neither.

Only the shape is checked here. Whether the tool exists, or the args fit it,
is the loop's business.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolCall:
    tool: str
    args: dict


@dataclass(frozen=True)
class Final:
    answer: str
    evidence: list


@dataclass(frozen=True)
class BadReply:
    reason: str  # says what is wrong, never repeats what the model sent


_CALL_KEYS = {"tool", "args"}
_FINAL_KEYS = {"answer", "evidence"}


def parse_reply(reply):
    """Return a ToolCall, a Final or a BadReply. Never raises."""
    if not isinstance(reply, dict):
        return BadReply("the reply must be a JSON object")
    keys = set(reply)
    if keys == _CALL_KEYS:
        return _parse_tool_call(reply)
    if keys == {"final"}:
        return _parse_final(reply["final"])
    return BadReply('the reply must have exactly the keys "tool" and "args", or exactly "final"')


def _parse_tool_call(reply):
    if not isinstance(reply["tool"], str):
        return BadReply('"tool" must be a string')
    if not isinstance(reply["args"], dict):
        return BadReply('"args" must be an object')
    return ToolCall(reply["tool"], reply["args"])


def _parse_final(final):
    if not isinstance(final, dict) or set(final) != _FINAL_KEYS:
        return BadReply('"final" must have exactly the keys "answer" and "evidence"')
    if not isinstance(final["answer"], str):
        return BadReply('"answer" must be a string')
    if not _is_list_of_ints(final["evidence"]):
        return BadReply('"evidence" must be a list of integers')
    return Final(final["answer"], final["evidence"])


def _is_list_of_ints(value):
    # type(x) is int: True is an int in Python, and 0.0 is not a step index.
    return isinstance(value, list) and all(type(item) is int for item in value)
