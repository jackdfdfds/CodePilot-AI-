"""Regression evidence comes only from approved, visible calls, never acceptance tests."""

import json
from collections import Counter
from decimal import Decimal
from itertools import permutations
from types import SimpleNamespace

import pytest
from bench.audit_multifile import COMPLETION_EXAMPLES, audit_completion, audit_recovery, audit_trace
from bench.check_interfaces import ARCHIVE, EXTRA, PRESERVE, PRESERVE_ARCHIVE
from bench.live_multifile import PINNED, PairedMeter, trial
from bench.multifile_cases import CASES, HIDDEN
from bench.multifile_metrics import (
    FOCUS,
    LIMIT,
    PRESERVATION,
    PRESERVATION_TICKETS,
    REGRESSIONS,
    SCOPE,
    prompt_digest,
    schedule,
)
from codepilot.interfaces import HEADER_NOTE, RECORD_NOTE, SEGMENT_NOTE, SOURCE_NOTE, interface_notes
from test_edit_completion import visible
from test_live_repairs import response
from test_multifile import baseline
from test_provider import KEY, call


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def test_preservation_schedule_keeps_the_three_prior_regressions_and_balances_order():
    data, api, preservation = read(COMPLETION_EXAMPLES), read(ARCHIVE), read(PRESERVE_ARCHIVE)
    after = {(r["id"], r["scenario"]): r for r in data["rows"] if r["arm"] == "after"}
    assert set(SCOPE) == {key for key in after if key[0] in preservation["cases"]}
    assert set(REGRESSIONS) == {
        key for key in FOCUS if preservation["cases"][key[0]][after[key]["patch_sha256"]]
    }
    assert all(after[k]["verified"] and not api["cases"][k[0]][after[k]["patch_sha256"]] for k in FOCUS)
    for name, repeats in PRESERVATION.items():
        cohort = PRESERVATION_TICKETS[name]
        if name == "preserve-final":
            assert set(cohort) == set(REGRESSIONS) | {k for k in SCOPE if k[0] == "csv"}
        plan = list(schedule(name))
        assert prompt_digest(name) == PINNED[name]
        assert len(plan) == 2 * repeats * len(cohort)
        assert PairedMeter("peak", Decimal(1), experiment=name).max_requests == len(plan) * LIMIT
        assert Counter((c.id, s, a) for c, s, a in plan[::2]) == {
            (case, scenario, arm): repeats // 2 for case, scenario in cohort for arm in ("before", "after")
        }
        assert all(a[:2] == b[:2] and a[2] != b[2] for a, b in zip(plan[::2], plan[1::2], strict=True))


@pytest.mark.parametrize("case_id", ["csv", "orders", "routes"])
def test_preservation_delivery_matches_visible_code_and_priors(tmp_path, case_id):
    case = next(c for c in CASES if c.id == case_id)
    originals = read(COMPLETION_EXAMPLES)
    old = next(r for r in originals["rows"] if r["id"] == case_id and r["scenario"] == "regular")
    payloads = {}
    for experiment, arm in (
        ("contracts-examples", "after"),
        ("preserve-scope", "before"),
        ("preserve-scope", "after"),
        ("preserve-final", "before"),
        ("preserve-final", "after"),
    ):
        sent = []
        lookups = [call(i, "read_file", file=name) for i, name in enumerate(case.files)]

        def fake(req, sent=sent, lookups=lookups):
            sent.append(json.loads(req.content))
            return response(lookups if len(sent) == 1 else None)

        meter = PairedMeter("peak", Decimal("0.5"), send=fake, experiment=experiment)
        row = trial(tmp_path / (experiment + arm), case, "regular", arm, meter, KEY, baseline(), {})
        assert len(sent) == 2 and len(row["calls"]) == 2
        assert row["calls"][0]["request_sha256"] == old["calls"][0]["request_sha256"]
        assert all(
            token not in str(sent)
            for token in (EXTRA, PRESERVE, HIDDEN, "test_root", "test_space_fields_are_data", "OriginalAPI")
        )
        assert RECORD_NOTE not in str(sent[0]) and SEGMENT_NOTE not in str(sent[0])
        payloads[experiment, arm] = sent
        audit_trace(row)
        audit_recovery(row, completion=True)
        audit_completion(
            row, contracts=True, examples=True, preserve=meter.preserve, header_checks=meter.header_checks
        )
        if meter.preserve:
            last = row["calls"][1]
            assert last["example_hint"]
            assert last["record_hint"] is (arm == "after" and case_id == "csv")
            assert last["segment_hint"] is (arm == "after" and case_id == "routes")
            if meter.header_checks:
                assert last["header_hint"] is (arm == "after" and case_id == "csv")
                assert (HEADER_NOTE in str(sent[1])) == last["header_hint"]
                row["calls"][0]["header_hint"] = True
                with pytest.raises(ValueError, match="Header"):
                    audit_completion(row, contracts=True, examples=True, preserve=True, header_checks=True)
                row["calls"][0]["header_hint"] = False
            row["calls"][0]["record_hint"] = True
            with pytest.raises(ValueError, match="Preservation"):
                audit_completion(
                    row, contracts=True, examples=True, preserve=True, header_checks=meter.header_checks
                )
    assert payloads["contracts-examples", "after"] == payloads["preserve-scope", "before"]
    assert payloads["preserve-final", "before"] == payloads["preserve-scope", "before"]
    assert (payloads["preserve-final", "after"] == payloads["preserve-scope", "after"]) == (case_id != "csv")
    assert (payloads["preserve-scope", "after"] == payloads["preserve-scope", "before"]) == (
        case_id == "orders"
    )


def note_for(files, *, excluded=(), truncated=()):
    seen = {k: set(range(1, len(v.splitlines()) + 1)) for k, v in files.items()}
    for k in truncated:
        seen[k].discard(1)
    project = SimpleNamespace(seen=seen, excluded=set(excluded))
    messages = [visible(k, v) for k, v in files.items()]
    return interface_notes(messages, project, examples=True, preserve=True)


def test_only_split_filters_and_aligned_calls_are_eligible_in_the_frozen_corpus():
    eligible = set()
    for case in CASES:
        files = {k: case.tree()[k].decode() for k in case.files}
        for size in range(len(files) + 1):
            for order in permutations(files, size):
                note = note_for({k: files[k] for k in order})
                assert len(note) <= 800
                for hint in (RECORD_NOTE, SEGMENT_NOTE):
                    if hint in note:
                        assert note.count(hint) == 1
                        eligible.add((case.id, hint))
                        required = {
                            "csv": {"importer.py", "rows.py"},
                            "routes": {"dispatch.py", "segments.py"},
                        }
                        assert required[case.id] <= set(order)
    assert eligible == {("csv", RECORD_NOTE), ("routes", SEGMENT_NOTE)}


def test_record_check_requires_a_filter_on_the_same_raw_line():
    source = "def tokenize(value): return [raw.split('PRIVATE') for raw in value.splitlines() if raw]"
    files = {
        "module.py": "from parse import tokenize as run\ndef apply(x): return run(x)",
        "parse.py": source,
    }
    text = note_for(files)
    assert RECORD_NOTE in text and "PRIVATE" not in text and SEGMENT_NOTE not in text
    for name in files:
        assert RECORD_NOTE not in note_for(files, excluded=[name])
        assert RECORD_NOTE not in note_for(files, truncated=[name])
    for alt in (
        source.replace("if raw", "if raw.strip()"),
        source.replace("if raw", "if skip"),
        source.replace("raw.split(", "other.split("),
        source.replace(".splitlines()", ".items()"),
        source.replace("'PRIVATE'", "separator"),
        source.replace(" if raw", ""),
    ):
        assert RECORD_NOTE not in note_for(dict(files, **{"parse.py": alt}))


def test_header_guidance_requires_the_first_item_of_the_exact_record_source():
    source = "def parse(t): return [s.split('DELIM') for s in t.splitlines() if s]"
    caller = (
        "from lib import parse as split, other, consume\n"
        "def read(data):\n    rows = split(data)\n    plain = other(data)\n    return consume(rows[0])"
    )
    files = {"lib.py": source + "\ndef other(t): return [t]\ndef consume(top): return top", "app.py": caller}
    advice = note_for(files)
    assert HEADER_NOTE in advice and RECORD_NOTE in advice and SOURCE_NOTE not in advice
    assert "DELIM" not in advice and "split(…)[0]" in advice
    for key in files:
        assert HEADER_NOTE not in note_for(files, excluded=[key])
        assert HEADER_NOTE not in note_for(files, truncated=[key])
    for sub in ("plain[0]", "rows[1]", "rows[-1]", "rows[False]", "rows", "rows[x]"):
        result = note_for(dict(files, **{"app.py": caller.replace("rows[0]", sub)}))
        assert HEADER_NOTE not in result and RECORD_NOTE in result
        if sub == "plain[0]":
            assert SOURCE_NOTE in result


def test_alignment_note_needs_same_explicit_separator_and_unshadowed_local_zip():
    source = "def parts(raw): return raw.strip().split('DO_NOT_COPY')"
    caller = (
        "from lib import parts\ndef align(x,y):\n    left=parts(x)\n"
        "    right=y.split('DO_NOT_COPY')\n    return list(zip(left, right))"
    )

    def hint(body):
        return note_for({"caller.py": body, "lib.py": source})

    text = hint(caller)
    assert SEGMENT_NOTE in text and "DO_NOT_COPY" not in text and RECORD_NOTE not in text
    for alt in (
        caller.replace("DO_NOT_COPY", "OTHER"),
        caller.replace("left, right", "left, y"),
        caller.replace("x,y", "x,y,zip"),
        caller.replace("x,y", "x,y,parts"),
        caller.replace("    return", "    right = y\n    return"),
        caller.replace("zip(left, right)", "[]"),
    ):
        assert SEGMENT_NOTE not in hint(alt)
