"""Sorting and continuation must be linked by a visible, unshadowed call chain."""

import json
from itertools import permutations
from types import SimpleNamespace

import httpx
import pytest
from bench.multifile_cases import CASES
from codepilot.interfaces import ORDER_NOTE, interface_notes
from conftest import await_run, create, local_client, request_data
from test_edit_completion import visible
from test_preservation import note_for
from test_provider import call, reply

FILES = {
    "flow.py": """from order import rank as arrange
from filters import beyond as accept
def collect(data, token=None):
    return [row for row in arrange(data) if token is None or accept(row, token)]
""",
    "order.py": "def rank(entries): return sorted(entries, key=lambda x: x['PRIVATE'])",
    "filters.py": "def beyond(entry, marker): return entry[1] > marker[1]",
}


def test_order_note_needs_both_retained_helpers_and_an_enabled_policy():
    messages = [visible(k, v) for k, v in FILES.items()]
    seen = {k: set(range(1, len(v.splitlines()) + 1)) for k, v in FILES.items()}
    project = SimpleNamespace(seen=seen, excluded=set())

    def advice(**flags):
        return interface_notes(messages, project, **{"examples": True, "preserve": True, **flags})

    note = advice()
    assert note.count(ORDER_NOTE) == 1 and "PRIVATE" not in note and len(note) <= 800
    assert ORDER_NOTE not in advice(examples=False)
    assert ORDER_NOTE not in advice(preserve=False)
    assert ORDER_NOTE not in advice(order_checks=False)
    for name in FILES:
        assert ORDER_NOTE not in note_for(FILES, excluded=[name])
        assert ORDER_NOTE not in note_for(FILES, truncated=[name])
    messages[-1]["role"] = "assistant"
    assert ORDER_NOTE not in advice()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("row for row", "token for row"),
        ("accept(row, token)", "accept(token, row)"),
        ("accept(row, token)", "accept(row, other)"),
        ("token is None", "other is None"),
        ("token is None", "token is not None"),
        ("or accept", "and accept"),
        ("arrange(data)", "other(data)"),
        ("    return [row", "    arrange = another\n    return [row"),
        ("token=None", "token=None, accept=None"),
        ("def collect", "accept = alternate\ndef collect"),
        ("def rank", "sorted = custom\ndef rank"),
        ("def rank", "@decorator\ndef rank"),
        ("sorted(entries,", "sorted(other,"),
        ("def beyond", "from another import beyond\ndef beyond"),
        ("def beyond", "@decorator\ndef beyond"),
        ("marker[1]", "marker[0]"),
        ("marker[1]", "marker[True]"),
        ("entry[1] >", "unknown[1] >"),
        ("entry[1] >", "entry[1] =="),
    ],
)
def test_unrelated_comparisons_and_shadowed_helpers_do_not_trigger(old, new):
    assert any(old in code for code in FILES.values())
    assert ORDER_NOTE not in note_for({path: code.replace(old, new) for path, code in FILES.items()})


def test_only_the_complete_ordering_chain_triggers_in_the_synthetic_corpus():
    for case in CASES:
        tree = case.tree()
        for size in range(len(case.files) + 1):
            for order in permutations(case.files, size):
                note = note_for({name: tree[name].decode() for name in order})
                assert len(note) <= 800
                assert (ORDER_NOTE in note) == (case.id == "cursor" and size == len(case.files))


@pytest.mark.parametrize("intent", ["ask", "auto", "edit"])
def test_order_note_only_reaches_edit_capable_requests_after_reads(db, intent):
    sent = []

    def send(req):
        sent.append(json.loads(req.content))
        if len(sent) == 1:
            return reply(calls=[call(1, "read_file", file="flow.py"), call(2, "read_file", file="order.py")])
        if len(sent) == 2:
            return reply(calls=[call(3, "read_file", file="filters.py")])
        return reply("已核对排序和筛选。")

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        client.test_root.mkdir(parents=True)
        for path, code in FILES.items():
            (client.test_root / path).write_text(code, encoding="utf8")
        data = request_data(goal="核对排序和筛选", intent=intent, max_calls=3, allow_project=True)
        run = await_run(client, create(client, data), "completed")
    assert len(sent) == 3 and not run["patch"]
    assert ORDER_NOTE not in str(sent[:2])
    assert (ORDER_NOTE in str(sent[2])) == (intent != "ask")
