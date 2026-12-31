"""Post-generation pytest sources for isolated replay. These do not affect the upstream score."""

WINDOWS = """import pytest
from more_itertools import replace


@pytest.mark.parametrize("width", [1, 2, 5])
@pytest.mark.parametrize("match", [False, True])
def test_empty_iterator_does_not_consult_predicate(width, match):
    calls = []

    def predicate(*items):
        calls.append(items)
        return match

    actual = list(replace(iter(()), predicate, ["hit"], window_size=width))
    assert (actual, calls) == ([], [])


@pytest.mark.parametrize("data,width", [
    ((None,), 3), ((None, 0), 5), ((0, None), 3), ((None, None), 1),
])
def test_short_windows_preserve_real_none(data, width):
    calls = []

    def predicate(*items):
        calls.append(items)
        return False

    assert list(replace(iter(data), predicate, ["hit"], window_size=width)) == list(data)
    assert calls == [data[i:i + width] for i in range(len(data))]


def test_match_skips_overlap_but_can_replace_a_real_none_at_the_end():
    calls = []

    def predicate(*items):
        calls.append(items)
        return items in ((None, 4), (None,))

    actual = list(replace(iter([7, None, 4, None]), predicate, ["hit"], window_size=2))
    assert actual == [7, "hit", "hit"]
    assert calls == [(7, None), (None, 4), (None,)]


def test_replacement_limit_preserves_later_windows():
    data = iter([None, 4, None, 4, 0])
    result = replace(data, lambda *items: items == (None, 4), [9], count=1, window_size=2)
    assert list(result) == [9, None, 4, 0]
"""

SLICES = """import pytest
from more_itertools import peekable


def tracked(data, reads):
    # Always finite, even if a faulty slice drains its entire input.
    for value in data:
        reads.append(value)
        yield value


@pytest.mark.parametrize("start,step", [(0, -1), (1, -3), (5, -1), (7, -2), (10, -4)])
def test_omitted_stop_reads_only_the_required_prefix(start, step):
    data, reads = list(range(24)), []
    items = peekable(tracked(data, reads))
    assert items[start::step] == data[start::step]
    assert reads == data[:start + 1]
    assert next(items) == data[0]
    assert list(items) == data[1:]


def test_preloaded_and_prepended_items_count_towards_the_required_prefix():
    data, reads = list(range(15)), []
    items = peekable(tracked(data, reads))
    assert items[3] == 3
    items.prepend(-2, -1)
    expected = [-2, -1] + data
    assert items[4::-2] == expected[4::-2]
    assert reads == data[:4]
    assert items[8::-3] == expected[8::-3]
    assert reads == data[:7]
    assert next(items) == -2
    assert items[8::-1] == expected[1:][8::-1]
    assert reads == data[:8]
    assert list(items) == expected[1:]


@pytest.mark.parametrize("start,stop,step", [
    (7, -1, -1), (7, -6, -2), (-2, None, -3), (None, None, -1), (None, 3, -2),
])
def test_explicit_negative_indices_and_implicit_start_need_the_tail(start, stop, step):
    data, reads = list(range(12)), []
    items = peekable(tracked(data, reads))
    assert items[start:stop:step] == data[start:stop:step]
    assert reads == data
    assert list(items) == data


@pytest.mark.parametrize("data", [[], [1, 2, 3]])
def test_start_beyond_end_preserves_remaining_input(data):
    items = peekable(iter(data))
    assert items[9::-2] == data[9::-2]
    assert list(items) == data


def test_zero_step_rejected_before_reading():
    reads = []
    items = peekable(tracked(range(4), reads))
    with pytest.raises(ValueError):
        items[2::0]
    assert reads == []
    assert list(items) == list(range(4))
"""

SUITES = {"M2": WINDOWS, "M3": SLICES}
