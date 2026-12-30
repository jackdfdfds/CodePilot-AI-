"""The state transition guard uses only retained code. Exercise the public auto endpoint offline."""

import json
from collections import Counter
from decimal import Decimal
from itertools import permutations

import pytest
from bench.audit_multifile import UNIFIED_INPUTS, audit_completion, audit_recovery, audit_trace
from bench.check_interfaces import EXTRA, PRESERVE
from bench.live_multifile import PINNED, PairedMeter, parameters, trial
from bench.multifile_cases import CASES, HIDDEN
from bench.multifile_metrics import LIMIT, UNIFIED, canonical, prompt_digest, schedule
from codepilot.interfaces import EXAMPLE_HINT, STATE_NOTE
from codepilot.providers import AUTO_SYSTEM
from test_live_repairs import response
from test_multifile import baseline
from test_preservation import note_for
from test_provider import KEY, call

# Captured on 9d505b7 using the fixed first-tool response below. No live model
# output is assumed reproducible after the first request.
POST_READ_INPUTS = {
    "unified": "7522514e4ebbd7db7b54342fd133e26a468da6736a2b3e4777e591afaa94e366",
    "unified-stress": "fc4c7c57a5dbda97f1ab3162e6eb1f6d7031ff1e566e5ab3e4d080e68b0e1500",
}

RULE = "def eligible(values, token): return not values.get(token)"
CALLER = """from rules import eligible as allowed
def apply(events):
    states = {}
    for event, key in events:
        if event == 'OPEN' and allowed(states, key):
            states[key] = True
        elif event == 'CLOSE' and states.get(key):
            states[key] = None
    return states
"""


def test_positive_lookup_and_matching_null_write_require_both_retained_modules():
    files = {"flow.py": CALLER, "rules.py": RULE}
    note = note_for(files)
    assert note.count(STATE_NOTE) == 1 and len(note) <= 800
    assert "OPEN" not in note and "CLOSE" not in note
    for name in files:
        assert STATE_NOTE not in note_for({name: files[name]})
        assert STATE_NOTE not in note_for(files, excluded=[name])
        assert STATE_NOTE not in note_for(files, truncated=[name])


@pytest.mark.parametrize(
    "old,new",
    [
        ("states.get(key)", "states.get(other)"),
        ("states.get(key)", "fallback.get(key)"),
        ("states.get(key)", "not states.get(key)"),
        ("states.get(key)", "states.get(key, 1)"),
        ("and states.get(key)", "or states.get(key)"),
        ("states[key] = None", "states[other] = None"),
        ("states[key] = None", "states[key] = False"),
        ("states[key] = None", "states[key] = None\n        else:\n            states[key] = None"),
        ("allowed(states, key)", "allowed(states, other)"),
        ("allowed(states, key)", "allowed(other, key)"),
        ("states = {}", "states = custom()"),
        ("def apply(events)", "def apply(events, allowed)"),
        ("not values.get(token)", "token not in values"),
        ("not values.get(token)", "not values.get(other)"),
        ("not values.get(token)", "not values.get(token, False)"),
        ("def eligible", "@wrapper\ndef eligible"),
    ],
)
def test_unrelated_guards_and_unknown_shapes_do_not_trigger(old, new):
    assert old in CALLER or old in RULE
    files = {"flow.py": CALLER.replace(old, new), "rules.py": RULE.replace(old, new)}
    assert STATE_NOTE not in note_for(files)


def test_state_hint_scope_in_the_original_corpus():
    for case in CASES:
        files = {name: case.tree()[name].decode() for name in case.files}
        for size in range(len(files) + 1):
            for order in permutations(files, size):
                note = note_for({k: files[k] for k in order})
                assert len(note) <= 800
                assert (STATE_NOTE in note) == ({"orders.py", "ledger.py"} <= set(order))
                if case.id == "orders":
                    assert (EXAMPLE_HINT in note) == (STATE_NOTE in note)


@pytest.mark.parametrize("name,old", zip(UNIFIED, ("contracts", "contracts-stress"), strict=True))
def test_unified_ticket_order_and_request_identity(tmp_path, name, old):
    plan = list(schedule(name))
    assert plan == list(schedule(old))
    assert prompt_digest(name) == PINNED[name] == PINNED[old]
    assert parameters(name)["intent"] == "auto"
    assert parameters(name)["entrypoint"] == "POST /api/runs"
    assert Counter(a for _, _, a in plan[::2]) == {"before": len(plan) // 4, "after": len(plan) // 4}
    initial, post_read = [], []
    controls = baseline()
    for case, scenario, _ in plan[::2]:
        reads = [call(i, "read_file", file=f) for i, f in enumerate(list(case.files)[:3])]
        hashes = {}
        for arm in ("before", "after"):
            replies = iter([response(reads), response()])
            meter = PairedMeter(
                "peak", Decimal(1), experiment=name, send=lambda _, replies=replies: next(replies)
            )
            assert meter.max_requests == len(plan) * LIMIT
            path = tmp_path / case.id / scenario / arm
            row = trial(path, case, scenario, arm, meter, KEY, controls, {})
            assert row["intent"] == "auto" and all(c["auto_system"] for c in row["calls"])
            assert not row["submitted"] and not row["verified"]
            assert len(row["calls"]) == 2
            assert row["calls"][1]["state_hint"] == (case.id == "orders" and arm == "after")
            hashes[arm] = [c["request_sha256"] for c in row["calls"]]
        assert hashes["before"][0] == hashes["after"][0]
        assert (hashes["before"][1] != hashes["after"][1]) == (case.id == "orders")
        initial.append(hashes["before"][0])
        post_read.append(hashes["before"][1])
    assert canonical(initial) == UNIFIED_INPUTS[name]
    assert canonical(post_read) == POST_READ_INPUTS[name]


@pytest.mark.parametrize("case_id", ["orders", "csv", "routes"])
def test_unified_treatment_only_changes_matching_post_read_advice(tmp_path, case_id):
    case = next(c for c in CASES if c.id == case_id)
    payloads = {}
    for arm in ("before", "after"):
        sent = []
        folder = tmp_path / arm

        def fake(req, sent=sent, folder=folder):
            body = json.loads(req.content)
            sent.append(body)
            assert body["messages"][0]["content"] == AUTO_SYSTEM
            assert not any((folder / "repair" / path).exists() for path in (HIDDEN, EXTRA, PRESERVE))
            assert all(x not in str(body) for x in (KEY, HIDDEN, EXTRA, PRESERVE, "test_unknown_cancel"))
            if len(sent) == 1:
                return response([call(i, "read_file", file=n) for i, n in enumerate(case.files)])
            if len(sent) < LIMIT:
                return response([call(10 + len(sent), "list_files", path="compat")])
            return response()

        meter = PairedMeter("peak", Decimal(1), send=fake, experiment="unified")
        row = trial(folder, case, "regular", arm, meter, KEY, baseline(), {})
        assert len(sent) == len(row["calls"]) == LIMIT
        assert row["calls"][-1]["auto_final"] and not row["calls"][-1]["final_hint"]
        assert not row["calls"][0]["state_hint"]
        assert row["calls"][1]["state_hint"] == (case_id == "orders" and arm == "after")
        audit_trace(row)
        audit_recovery(row, completion=True)
        flags = dict(contracts=True, examples=True, preserve=True, header_checks=True, unified=True)
        audit_completion(row, **flags)
        for field in ("state_hint", "auto_system", "auto_final"):
            row["calls"][0][field] ^= True
            with pytest.raises(ValueError):
                audit_completion(row, **flags)
            row["calls"][0][field] ^= True
        payloads[arm] = sent
    assert payloads["before"][0] == payloads["after"][0]
    assert (payloads["before"] == payloads["after"]) == (case_id != "orders")
