"""One strict JSON policy, shared by the queue and the agent."""

import json


def dumps_strict(value):
    """Encode `value` as JSON, or raise ValueError/TypeError if it cannot be.

    `allow_nan=False` rejects NaN and Infinity: Python writes them, but they
    are not valid JSON, so another reader could not parse the stored text.
    """
    return json.dumps(value, allow_nan=False)


def canonical(value):
    """Stable text for comparing two values: the same data gives the same text."""
    return json.dumps(value, sort_keys=True, allow_nan=False)
