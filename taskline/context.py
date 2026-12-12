"""Keeping the conversation within max_context_chars."""

TRIMMED = "[trimmed]"


def trim_context(messages, max_chars):
    """Shrink old tool results, in place, until the conversation fits or nothing is left to shrink.

    Only the content of `tool` messages is ever replaced, oldest first, one at a
    time, stopping as soon as the total is no longer above `max_chars`. The system
    message, the user message, every assistant message and the newest tool message
    are never touched, and no message is removed. If it still does not fit, the
    caller calls the model anyway.
    """
    total = sum(len(message["content"]) for message in messages)
    for index in _old_tool_messages(messages):
        if total <= max_chars:
            return
        total += len(TRIMMED) - len(messages[index]["content"])
        messages[index]["content"] = TRIMMED


def _old_tool_messages(messages):
    """Positions of every tool message except the newest, oldest first."""
    tool_positions = [i for i, message in enumerate(messages) if message["role"] == "tool"]
    return tool_positions[:-1]
