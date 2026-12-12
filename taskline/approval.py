"""Asking the user before a gated tool runs."""


def ask_user(approve, question):
    """True only if the user clearly said yes to exactly this question.

    Anything else is a no: a wrong id, a missing key, a value that is not a
    dict, an exception from `approve`, or no `approve` at all.
    """
    if approve is None:
        return False
    try:
        return _is_yes(approve(question), question["input_id"])
    except Exception:
        return False


def _is_yes(answer, input_id):
    return (
        isinstance(answer, dict)
        and answer.get("input_id") == input_id
        and answer.get("decision") == "approve"
    )
