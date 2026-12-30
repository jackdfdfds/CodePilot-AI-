"""Rebuild the published 14-test comparisons without a provider or local project."""

from decimal import Decimal

import pytest
from bench import audit_preservation as study
from bench.check_interfaces import EXTRA, PRESERVE
from bench.check_multifile import BASELINE, IMPL
from bench.multifile_cases import HIDDEN, PUBLIC
from bench.multifile_metrics import LIMIT, RECOVERY_ARMS

DOCS = BASELINE.parent


def archives(tag="focus"):
    return (
        study.read(DOCS / f"v5-preserve-{tag}.json"),
        study.read(BASELINE),
        study.read(DOCS / f"v5-preserve-{tag}-checks.json"),
    )


@pytest.mark.parametrize("tag,pairs", [("focus", 12), ("scope", 18), ("final", 16)])
def test_archived_scores_count_all_pairs_and_billed_calls(tag, pairs):
    report, controls, results = archives(tag)
    totals = study.summarize(report, controls, results)
    assert totals["usage"]["pairs"] == pairs
    assert totals["usage"]["interrupted_requests"] == 0
    assert study.table(totals) in (DOCS / "v5-preservation.md").read_text(encoding="utf8")
    group = totals["all"]
    assert sum(group["paired"].values()) == pairs
    for arm in RECOVERY_ARMS:
        rows = [r for r in report["rows"] if r["arm"] == arm]
        calls = [c for r in rows for c in r["calls"]]
        arm_stats = group[arm]
        assert pairs == arm_stats["tasks"] == len(rows)
        assert all(0 < len(r["calls"]) <= LIMIT for r in rows)
        assert arm_stats["calls"] == len(calls)
        assert Decimal(arm_stats["cost_cny"]) == sum(Decimal(c["cost_cny"]) for c in calls)
        assert arm_stats["passed_14"] <= arm_stats["passed_12"] <= arm_stats["passed_8"] <= pairs
        assert arm_stats["passed_14"] == sum(
            r["verified"] and not results["cases"][r["id"]][r["patch_sha256"]] for r in rows
        )
        if tag == "scope":
            for field in ("tasks", "calls", "passed_8", "passed_12", "passed_14", "regressions"):
                assert arm_stats[field] == totals["targets"][arm][field] + totals["remaining"][arm][field]
            assert totals["seven"][arm]["tasks"] == 14
            assert not any(
                c["record_hint"] or c["segment_hint"] for r in rows if r["id"] == "orders" for c in r["calls"]
            )
        elif tag == "final":
            assert totals["targets"][arm]["tasks"] == totals["csv"][arm]["tasks"] == 12
            assert arm_stats["header_guided"] == sum(
                any(c["header_hint"] for c in r["calls"]) for r in rows if r["id"] == "csv"
            )
            if arm == "before":
                assert not arm_stats["header_guided"]
            else:
                assert arm_stats["header_guided"] > 0
        else:
            assert arm_stats["passed_14"] == (4 if arm == "before" else 12)
            assert arm_stats["guided"] == (0 if arm == "before" else 12)
            assert group["paired"] == dict(both=4, gained=8, lost=0, neither=0)


@pytest.mark.parametrize(
    "issue,message",
    [
        ("arm", "Unmatched pair"),
        ("price", "Incorrect price"),
        ("source", "Candidate hash mismatch"),
        ("initial", "Changed initial request"),
        ("image", "Replay protocol"),
        ("missing", "Missing candidate"),
        ("control", "Previously tested result"),
        ("hidden", "Replayed eight-test"),
        ("unknown", "Invalid failure list"),
    ],
)
def test_reject_changed_comparisons(issue, message):
    report, controls, results = archives()
    first = report["rows"][0]
    csv = results["cases"]["csv"]
    if issue == "arm":
        first["arm"] = "after"
    elif issue == "price":
        first["calls"][0]["cost_cny"] = "0"
    elif issue == "source":
        report["candidates"][first["patch_sha256"]]["rows.py"] += "\n"
    elif issue == "initial":
        for r in report["rows"]:
            if (r["id"], r["scenario"]) == ("csv", "regular"):
                r["calls"][0]["request_sha256"] = "f" * 64
    elif issue == "image":
        results["image"] = "other"
    elif issue == "missing":
        del csv[first["patch_sha256"]]
    elif issue == "control":
        csv["original"].remove(next(k for k in csv["original"] if k.startswith(EXTRA)))
    elif issue == "hidden":
        key = first["patch_sha256"]
        csv[key] = sorted([*csv[key], next(k for k in csv["original"] if k.startswith(HIDDEN))])
    elif issue == "unknown":
        csv[first["patch_sha256"]] = ["made_up"]
    with pytest.raises(ValueError, match=message):
        study.summarize(report, controls, results)


def test_missing_submission_keeps_denominator_and_interrupted_usage():
    report, _, results = archives()
    success = report["rows"][1]
    call = success["calls"][0]
    failed = dict(id="csv", calls=[call] * LIMIT, submitted=False, verified=False)
    stats = study._measure([failed], results)
    assert stats["tasks"] == stats["exhausted"] == stats["no_patch"] == 1
    assert stats["passed_14"] == stats["passed_12"] == stats["passed_8"] == stats["regressions"] == 0
    assert stats["per_fixed_cny"] is None
    stats = study._measure([failed, success], results, [dict(calls=[call])])
    assert stats["tasks"] == 2 and stats["passed_14"] == 1
    assert stats["calls"] == len(success["calls"]) + LIMIT + 1
    assert Decimal(stats["per_fixed_cny"]) == sum(
        Decimal(c["cost_cny"]) for c in [*success["calls"], *failed["calls"], call]
    )


def test_replay_requires_all_four_test_files_and_no_skips(monkeypatch):
    report, controls, _ = archives()
    monkeypatch.setattr(study, "docker_cli", lambda _: ("simulated", controls["image"]))

    def skipped(cli, image, directory, tree, tests, params):
        assert set(tests) == {PUBLIC, HIDDEN, EXTRA, PRESERVE} <= tree.keys()
        case = next(c for c in study.CASES if c.id == "csv")
        assert all(tree[k] == v for k, v in case.tree(IMPL[0], include_hidden=True).items())
        return dict.fromkeys(study.expected(case), "skip")

    monkeypatch.setattr(study, "run_suite", skipped)
    with pytest.raises(ValueError, match="Missing or skipped"):
        study.replay(report, controls)
