"""Running a tool, retrying the errors the tool says are worth retrying."""

from taskline.definitions import Transient


def call_tool(tool, args, transient_retries):
    """Call `tool.fn(**args)`. A Transient error is retried at once, up to
    `transient_retries` more times, without going back to the model.

    Any other exception, and a Transient that keeps happening, propagates.
    """
    retries_left = transient_retries
    while True:
        try:
            return tool.fn(**args)
        except Transient:
            if retries_left <= 0:
                raise
            retries_left -= 1
