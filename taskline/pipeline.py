"""What happens to one model reply. The checks run in a fixed order and the first
that applies decides: not a valid reply, unknown tool, wrong arguments, repeated
call, declined earlier, not approved now, tool failed, tool succeeded.

A ToolPipeline lives for one run. It remembers the steps taken, the replies that
were invalid in a row, the last call and how often it repeated, and the calls
the user declined. Each reply goes in; a Turn comes out: either the observation
to show the model, or the reason the run is over.
"""

import copy
import json
import uuid
from dataclasses import dataclass

from taskline.approval import ask_user
from taskline.arguments import check_args
from taskline.execution import call_tool
from taskline.messages import (
    BAD_ARGS,
    BAD_REPLY,
    DECLINED,
    LOOP,
    TOOL_ERROR,
    UNKNOWN_TOOL,
    error_observation,
    ok_observation,
)
from taskline.redaction import redact_args, scrub_text

_LOOP_WARNING_AT = 3  # the 3rd identical call in a row is refused
_LOOP_END_AT = 4  # the 4th ends the run


@dataclass(frozen=True)
class Ending:
    status: str
    reason: str


@dataclass(frozen=True)
class Turn:
    """Either `observation` (the run goes on) or `ending` (the run is over)."""

    observation: dict | None = None
    ending: Ending | None = None


class ToolPipeline:
    def __init__(self, tools, config, approve=None):
        self._tools = {tool.name: tool for tool in tools}
        self._config = config
        self._approve = approve
        self.steps = []
        self._invalid_in_a_row = 0
        self._last_call = None  # (tool name, args) of the previous valid call
        self._repeats = 0
        self._declined = []  # (tool name, args) the user said no to

    # -- a reply that is not a tool call --------------------------------

    def bad_reply(self, reason):
        return self._invalid(error_observation(BAD_REPLY, reason))

    # -- a tool call: the checks below run in order ---------------------

    def tool_call(self, call):
        tool = self._tools.get(call.tool)
        if tool is None:
            self._add_step(call, tool=None, ok=False)
            return self._invalid(error_observation(UNKNOWN_TOOL, self._known_tools_text()))
        problem = check_args(tool, call.args)
        if problem:
            self._add_step(call, tool, ok=False)
            return self._invalid(error_observation(BAD_ARGS, problem))
        self._invalid_in_a_row = 0  # a call whose tool and arguments are valid resets the invalid-reply count
        return self._valid_call(call, tool)

    def _valid_call(self, call, tool):
        repeats = self._count_repeats(call)
        if repeats >= _LOOP_END_AT:
            return self._end(call, tool, Ending("failed", "loop"))
        if repeats == _LOOP_WARNING_AT:
            self._add_step(call, tool, ok=False)
            return Turn(error_observation(LOOP, "you made this same call 3 times in a row"))
        if tool.gated:
            return self._gated_call(call, tool)
        return self._execute(call, tool)

    def _gated_call(self, call, tool):
        if self._was_declined(call):
            return self._end(call, tool, Ending("declined", "declined"))
        if not self._user_approves(call, tool):
            self._declined.append(self._identity(call))
            self._add_step(call, tool, ok=False)
            return Turn(error_observation(DECLINED, "the user did not approve this call"))
        return self._execute(call, tool)

    def _execute(self, call, tool):
        try:
            result = call_tool(tool, call.args, self._config.transient_retries)
            json.dumps(result)  # a result JSON cannot hold is an error, not a crash
        except Exception as error:
            self._add_step(call, tool, ok=False)
            return Turn(error_observation(TOOL_ERROR, self._error_text(call, tool, error)))
        self._add_step(call, tool, ok=True)
        return Turn(ok_observation(result))

    # -- loop detection --------------------------------------------------

    def _count_repeats(self, call):
        """How many times in a row this exact call has now been made, this one included."""
        identity = self._identity(call)
        self._repeats = self._repeats + 1 if identity == self._last_call else 1
        self._last_call = identity
        return self._repeats

    def _was_declined(self, call):
        return self._identity(call) in self._declined

    @staticmethod
    def _identity(call):
        # Plain == on the args: key order does not matter, and nothing is hashed.
        return (call.tool, copy.deepcopy(call.args))

    # -- approval --------------------------------------------------------

    def _user_approves(self, call, tool):
        question = {
            "input_id": uuid.uuid4().hex,  # a new one for every question
            "tool": tool.name,
            "args": redact_args(tool, call.args),  # a copy: the tool still gets the original
        }
        return ask_user(self._approve, question)

    # -- steps and text --------------------------------------------------

    def _end(self, call, tool, ending):
        self._add_step(call, tool, ok=False)
        return Turn(ending=ending)

    def _invalid(self, observation):
        self._invalid_in_a_row += 1
        if self._invalid_in_a_row >= self._config.max_invalid_replies:
            return Turn(ending=Ending("failed", "invalid_replies"))
        return Turn(observation)

    def _add_step(self, call, tool, ok):
        # Every tool call is a step, whether or not it ran. Secret values are hidden.
        args = copy.deepcopy(call.args) if tool is None else redact_args(tool, call.args)
        self.steps.append({"index": len(self.steps), "tool": call.tool, "args": args, "ok": ok})

    def _known_tools_text(self):
        return "no such tool. Available tools: " + ", ".join(self._tools)

    @staticmethod
    def _error_text(call, tool, error):
        try:
            message = str(error)
        except Exception:  # an exception whose own __str__ fails must not crash the run
            message = "(error text unavailable)"
        text = f"{type(error).__name__}: {message}" if message else type(error).__name__
        return scrub_text(tool, call.args, text)
