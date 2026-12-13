"""Check a submit() request and return it in one normalised form.

Nothing here touches the database. The queue calls `validate_request` first,
so a bad request is refused before anything is stored.
"""

import re

from taskline.errors import ValidationError

_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_CURRENCY = re.compile(r"[A-Z]{3}")

_REQUIRED_KEYS = ("run_id", "user_id", "task")
_OPTIONAL_KEYS = ("priority", "budget")
_BUDGET_KEYS = ("amount_minor", "currency")

_MAX_TASK_CHARS = 2000
_DEFAULT_PRIORITY = 5


def validate_request(request):
    """Return a new dict with every field checked and every default filled in."""
    _check_keys(request, _REQUIRED_KEYS, _OPTIONAL_KEYS, "request")
    return {
        "run_id": _validate_run_id(request["run_id"]),
        "user_id": _validate_user_id(request["user_id"]),
        "task": _validate_task(request["task"]),
        "priority": _validate_priority(request.get("priority", _DEFAULT_PRIORITY)),
        "budget": _validate_budget(request.get("budget")),
    }


def is_storable_text(value):
    """True for a str the database can hold (a lone surrogate such as "\\ud800" cannot be)."""
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _check_keys(value, required, optional, where):
    """The value must be a dict whose keys are all allowed and all required ones present."""
    if not isinstance(value, dict):
        raise ValidationError(f"{where} must be a dict")
    allowed = set(required) | set(optional)
    unknown = [key for key in value if key not in allowed]
    if unknown:
        raise ValidationError(f"{where} has unknown keys: {sorted(map(str, unknown))}")
    missing = [key for key in required if key not in value]
    if missing:
        raise ValidationError(f"{where} is missing keys: {missing}")


def _is_int(value):
    # `isinstance(True, int)` is True in Python, so compare the exact type.
    return type(value) is int


def _validate_run_id(value):
    # fullmatch, not `^...$`: `$` would let a trailing newline through.
    if not isinstance(value, str) or not _RUN_ID.fullmatch(value):
        raise ValidationError("run_id must be 1 to 64 characters from A-Z a-z 0-9 _ -")
    return value


def _validate_user_id(value):
    if not _is_int(value) or value <= 0:
        raise ValidationError("user_id must be an int above 0")
    return value


def _validate_task(value):
    if not isinstance(value, str) or not 1 <= len(value) <= _MAX_TASK_CHARS:
        raise ValidationError(f"task must be a string of 1 to {_MAX_TASK_CHARS} characters")
    if not value.strip():
        raise ValidationError("task must not be only whitespace")
    try:
        value.encode("utf-8")  # the database stores text as UTF-8; a lone surrogate cannot be
    except UnicodeEncodeError:
        raise ValidationError("task must be valid text") from None
    return value  # stored exactly as given, never stripped


def _validate_priority(value):
    if not _is_int(value) or not 0 <= value <= 9:
        raise ValidationError("priority must be an int from 0 to 9")
    return value


def _validate_budget(value):
    if value is None:
        return None
    _check_keys(value, _BUDGET_KEYS, (), "budget")
    return {
        "amount_minor": _validate_amount_minor(value["amount_minor"]),
        "currency": _validate_currency(value["currency"]),
    }


def _validate_amount_minor(value):
    if not _is_int(value) or value < 0:
        raise ValidationError("amount_minor must be an int of 0 or more")
    return value


def _validate_currency(value):
    # An explicit A-Z class: str.isalpha()/isupper() would accept non-ASCII letters.
    if not isinstance(value, str) or not _CURRENCY.fullmatch(value):
        raise ValidationError("currency must be exactly three letters A-Z")
    return value
