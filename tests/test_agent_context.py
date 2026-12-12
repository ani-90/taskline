import copy

from taskline.context import TRIMMED, trim_context


def conversation(*tool_contents, system="s", user="u"):
    """system, user, then an (assistant, tool) pair for each tool content."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for content in tool_contents:
        messages.append({"role": "assistant", "content": "a"})
        messages.append({"role": "tool", "content": content})
    return messages


def total(messages):
    return sum(len(message["content"]) for message in messages)


def contents(messages):
    return [message["content"] for message in messages]


def test_a_conversation_that_fits_is_left_alone():
    messages = conversation("x" * 100, "y" * 100)
    before = copy.deepcopy(messages)

    trim_context(messages, max_chars=10_000)

    assert messages == before


def test_a_total_exactly_at_the_limit_is_not_above_it_so_nothing_is_trimmed():
    messages = conversation("x" * 100, "y" * 100)
    before = copy.deepcopy(messages)

    trim_context(messages, max_chars=total(messages))

    assert messages == before


def test_one_character_over_trims_the_oldest_tool_message_only():
    messages = conversation("x" * 100, "y" * 100, "z" * 100)

    trim_context(messages, max_chars=total(messages) - 1)

    assert contents(messages)[3] == TRIMMED
    assert contents(messages)[5] == "y" * 100
    assert contents(messages)[7] == "z" * 100


def test_it_stops_as_soon_as_the_total_fits():
    messages = conversation("x" * 100, "y" * 100, "z" * 100)
    after_one_trim = total(messages) - 100 + len(TRIMMED)

    trim_context(messages, max_chars=after_one_trim)

    assert contents(messages)[3] == TRIMMED
    assert contents(messages)[5] == "y" * 100  # fits already: not touched


def test_it_trims_one_at_a_time_oldest_first_until_it_fits():
    messages = conversation("x" * 100, "y" * 100, "z" * 100)
    after_two_trims = total(messages) - 200 + 2 * len(TRIMMED)

    trim_context(messages, max_chars=after_two_trims)

    assert contents(messages)[3] == contents(messages)[5] == TRIMMED
    assert contents(messages)[7] == "z" * 100  # the newest is never trimmed
    assert total(messages) <= after_two_trims


def test_the_newest_tool_message_is_never_trimmed_even_when_it_alone_is_too_big():
    messages = conversation("x" * 50, "y" * 5000)

    trim_context(messages, max_chars=100)

    assert contents(messages)[3] == TRIMMED
    assert contents(messages)[5] == "y" * 5000
    assert total(messages) > 100  # still does not fit: the caller goes ahead anyway


def test_the_only_tool_message_is_the_newest_so_it_is_kept():
    messages = conversation("x" * 5000)

    trim_context(messages, max_chars=10)

    assert contents(messages)[3] == "x" * 5000


def test_system_user_and_assistant_messages_are_never_touched():
    messages = conversation("x" * 100, "y" * 100, system="S" * 500, user="U" * 500)
    for message in messages:
        if message["role"] == "assistant":
            message["content"] = "A" * 300

    trim_context(messages, max_chars=1)

    assert contents(messages)[0] == "S" * 500
    assert contents(messages)[1] == "U" * 500
    assert [c for m, c in zip(messages, contents(messages)) if m["role"] == "assistant"] == ["A" * 300] * 2


def test_no_message_is_ever_removed_or_reordered():
    messages = conversation("x" * 100, "y" * 100, "z" * 100)
    roles = [message["role"] for message in messages]

    trim_context(messages, max_chars=1)

    assert [message["role"] for message in messages] == roles


def test_a_conversation_with_no_tool_messages_cannot_be_trimmed():
    messages = conversation(system="S" * 5000)
    before = copy.deepcopy(messages)

    trim_context(messages, max_chars=10)

    assert messages == before


def test_trimming_twice_changes_nothing_the_second_time():
    messages = conversation("x" * 100, "y" * 100, "z" * 100)
    trim_context(messages, max_chars=250)
    once = copy.deepcopy(messages)

    trim_context(messages, max_chars=250)

    assert messages == once


def test_the_replacement_is_exactly_the_marker():
    assert TRIMMED == "[trimmed]"
