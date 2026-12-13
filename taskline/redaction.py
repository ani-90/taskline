"""Keeping a tool's secret params out of everything except the tool itself."""

import copy
import json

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
    secrets = set()
    for name in tool.secret_params:
        if name in args:
            secrets.update(_spellings(args[name]))
    for secret in sorted(filter(None, secrets), key=len, reverse=True):  # longest first
        text = text.replace(secret, REDACTED)
    return text


def _spellings(value):
    """The ways an error message may write a secret: as it is, as repr() writes it
    (a newline becomes backslash-n) and as JSON writes it (an accented letter becomes
    a backslash-u escape). An exception built with %r or json.dumps quotes one of these."""
    text = str(value)
    return {
        text,
        repr(text)[1:-1],
        json.dumps(text)[1:-1],
        json.dumps(text, ensure_ascii=False)[1:-1],
    }
