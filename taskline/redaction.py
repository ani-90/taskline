"""Keeping a tool's secret params out of everything except the tool itself."""

import copy

REDACTED = "[redacted]"


def redact_args(tool, args):
    """A deep copy of `args` with every secret param replaced. `args` is untouched."""
    safe = copy.deepcopy(args)
    for name in tool.secret_params:
        if name in safe:
            safe[name] = REDACTED
    return safe


def scrub_text(tool, args, text):
    """`text` with every secret value in `args` replaced, e.g. an error that quoted one."""
    secrets = [str(args[name]) for name in tool.secret_params if name in args]
    for secret in sorted(filter(None, secrets), key=len, reverse=True):  # longest first
        text = text.replace(secret, REDACTED)
    return text
