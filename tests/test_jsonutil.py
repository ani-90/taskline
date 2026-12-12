import pytest

from taskline.jsonutil import canonical, dumps_strict


def test_plain_data_encodes():
    assert dumps_strict({"a": [1, "x", None]}) == '{"a": [1, "x", null]}'


@pytest.mark.parametrize("bad", [{1, 2}, object(), float("nan"), float("inf")])
def test_values_json_cannot_hold_are_refused(bad):
    with pytest.raises((TypeError, ValueError)):
        dumps_strict(bad)


def test_canonical_ignores_key_order():
    assert canonical({"a": 1, "b": 2}) == canonical({"b": 2, "a": 1})
