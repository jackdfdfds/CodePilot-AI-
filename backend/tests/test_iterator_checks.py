"""Iterator diagnostics require related operations in a single visible function."""

import ast

import pytest
from codepilot.iterator_checks import SLICE_CHECK, WINDOW_CHECK, iterator_checks

SLICE = """def view(self, key):
    stride = 1 if key.step is None else key.step
    first = key.start
    if stride < 0:
        last = -limit - 1 if key.stop is None else key.stop
    else:
        last = limit if key.stop is None else key.stop
    if first < 0 or last < 0:
        self.pending.extend(self.source)
    else:
        missing = max(first, last) + 1 - len(self.pending)
        if missing > 0:
            self.pending.extend(islice(self.source, missing))
    return list(self.pending)[key]
"""
WINDOW = """def spans(items, width, use):
    padded = chain(items, repeat(hidden_token, width - 1))
    blocks = build(padded, width)
    for block in blocks:
        args = tuple(x for x in block if x is not hidden_token)
        if args and use(*args):
            yield args[0]
"""


def notes(code):
    return iterator_checks(ast.parse(code).body[0])


def test_reverse_slice_looks_beyond_the_default_value():
    assert notes(SLICE) == [SLICE_CHECK]
    # A different negative default still falls into the unbounded branch.
    assert notes(SLICE.replace("-limit - 1", "-1")) == [SLICE_CHECK]
    assert notes(SLICE.replace("islice(", "itertools.islice(")) == [SLICE_CHECK]
    assert notes(SLICE.replace("self.pending", "buffer").replace("self.source", "stream")) == [SLICE_CHECK]
    assert "显式负终点" in SLICE_CHECK and "已有缓存" in SLICE_CHECK and "后续迭代" in SLICE_CHECK
    assert "limit" not in SLICE_CHECK and "pending" not in SLICE_CHECK


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("last < 0", "(last < 0 and key.stop is not None)"),
        ("last < 0", "other < 0"),
        ("if first < 0", "last = another_limit\n    if first < 0"),
        ("if first < 0", "key = another_key\n    if first < 0"),
        ("limit if key.stop is None else key.stop", "limit if other.stop is None else other.stop"),
        ("key.step", "another.step"),
        ("key.start", "another.start"),
        ("key.stop is None", "other.stop is None"),
        ("self.pending.extend(islice", "self.history.extend(islice"),
        ("islice(self.source", "islice(self.unrelated"),
        ("self.pending.extend(self.source)", "self.pending.append(self.source)"),
        (
            "self.pending.extend(self.source)",
            "if key.stop is not None:\n            self.pending.extend(self.source)",
        ),
        ("islice(", "service.islice("),
        ("self, key", "self, key, *, islice"),
        ("stride = ", "islice = custom\n    stride = "),
    ],
)
def test_unrelated_or_already_guarded_slices(before, after):
    assert not notes(SLICE.replace(before, after))


def test_padding_and_window_consumer_share_the_width():
    assert notes(WINDOW) == [WINDOW_CHECK]
    qualified = WINDOW.replace("chain(", "itertools.chain(").replace("repeat(", "itertools.repeat(")
    assert notes(qualified) == [WINDOW_CHECK]
    assert notes(WINDOW.replace("hidden_token", "'sample text'")) == [WINDOW_CHECK]
    assert "原始空输入" in WINDOW_CHECK and "None" in WINDOW_CHECK and "保留首项" in WINDOW_CHECK
    assert "hidden_token" not in WINDOW_CHECK and "sample text" not in WINDOW_CHECK


def test_peeking_at_the_padded_stream_can_still_observe_a_filled_window():
    peek = """first = next(blocks, None)
    if first is None:
        return
    blocks = chain((first,), blocks)
    """
    assert notes(WINDOW.replace("for block", peek + "for block")) == [WINDOW_CHECK]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("build(padded, width)", "build(padded, width, fillvalue=hidden_token)"),
        ("build(padded, width)", "build(padded, width, hidden_token)"),
        ("build(padded, width)", "build(items, width)"),
        ("build(padded, width)", "build(padded, size)"),
        ("width - 1", "width + 1"),
        ("chain(items", "chain(other"),
        ("items, width, use", "items, width, use, chain"),
        ("padded = chain", "repeat = other\n    padded = chain"),
        ("padded = chain", "items = restored\n    padded = chain"),
        ("repeat(", "other.repeat("),
        ("chain(", "other.chain("),
        ("blocks =", "padded = another\n    blocks ="),
        ("blocks =", "width = 1\n    blocks ="),
        ("for block", "blocks = another\n    for block"),
    ],
)
def test_unrelated_or_explicitly_filled_windows(before, after):
    assert not notes(WINDOW.replace(before, after))


@pytest.mark.parametrize("source", [SLICE, WINDOW])
def test_text_and_nested_code_do_not_leak_into_the_enclosing_function(source):
    assert not notes(f"def outer():\n    {source!r}")
    assert not notes("def outer():\n    " + source.replace("\n", "\n    "))
