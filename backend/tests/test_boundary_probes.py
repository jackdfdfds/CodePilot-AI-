"""Offline checks on the diagnostic report. No model calls, snapshots or Docker required."""

import pytest
from bench.check_boundaries import VIEWS, check_results
from bench.oss_suite import ROOT
from bench.oss_transfer import read


def report():
    return read(ROOT / "docs/v5-boundary-probes.json")


def test_controls_archived_candidates_and_review_risk_are_separate():
    data = report()
    assert data["checked"] == 64
    assert data["signature_changes"] == [["H1", "reverse-after", "src/humanize/time.py"]]
    assert set(data["probes"]) == set(data["windows"]) == set(VIEWS)
    assert all(v == {"base": True, "official": False} for v in data["windows"].values())
    counts = {"M2": (12, 4), "M3": (14, 6), "H5": (11, 4)}
    for label, results in data["probes"].items():
        check_results(results)
        assert (results["base"]["total"], results["base"]["failed"]) == counts[label]


@pytest.mark.parametrize(
    "variant,change",
    [
        ("base", {"rc": 0, "failed": 0, "failures": []}),
        ("official", {"rc": 1}),
        ("first-before", {"suite": "different"}),
        ("first-after", {"errors": 1}),
        ("reverse-before", {"skipped": 1}),
        ("reverse-after", {"failures": []}),
        ("first-after", None),
    ],
)
def test_missing_or_incomparable_results_cannot_count_as_a_replay(variant, change):
    results = report()["probes"]["M3"]
    if change is None:
        del results[variant]
    else:
        results[variant].update(change)
    with pytest.raises(ValueError):
        check_results(results)
