"""Do the args the model sent fit the tool? Same names, exact types, nothing extra."""


def check_args(tool, args):
    """Return None if `args` fit `tool.params`, else a short description of what is wrong.

    The description names keys and types, never values: a value might be a secret.
    """
    problems = _key_problems(tool.params, args) + _type_problems(tool.params, args)
    return "; ".join(problems) or None


def _key_problems(params, args):
    problems = []
    missing = [name for name in params if name not in args]
    unexpected = sorted(str(key) for key in args if key not in params)
    if missing:
        problems.append(f"missing args: {missing}")
    if unexpected:
        problems.append(f"unexpected args: {unexpected}")
    return problems


def _type_problems(params, args):
    return [
        f"{name} must be {_type_name(expected)}, got {type(args[name]).__name__}"
        for name, expected in params.items()
        if name in args and not _fits(args[name], expected)
    ]


def _fits(value, expected):
    # Exact types: True is an int and 4.0 is not one. The single exception is that
    # a float param also takes an int, but still never a bool.
    if expected is float:
        return type(value) in (int, float)
    return type(value) is expected


def _type_name(kind):
    return getattr(kind, "__name__", str(kind))
