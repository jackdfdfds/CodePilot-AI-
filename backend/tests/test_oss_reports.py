"""No Docker, network, credential, or project state is needed to audit this run."""

import json
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from bench.oss_compare import compared, matrix
from bench.oss_results import ARMS, audit, decode, encode, fee, outcome, schedule, tariff
from bench.oss_suite import CASES, SPEC, digest, passed, safe

REPORT = Path(__file__).resolve().parents[2] / "docs" / "v5-oss.json"


def test_known_repos_distinct_revisions_and_balanced_order():
    assert Counter(c["project"] for c in CASES.values()) == {"more": 4, "humanize": 3, "semver": 3}
    assert len({c[key] for c in CASES.values() for key in ("base", "fix")}) == 20
    pairs = list(schedule())
    assert Counter(arm for _, arm in pairs[::2]) == dict.fromkeys(ARMS, 5)
    for (first, a), (second, b) in zip(pairs[::2], pairs[1::2], strict=True):
        assert first == second and a != b
    assert set(SPEC["order"]) == set(CASES)


def test_git_object_paths_and_package_local_edits_only():
    for path in ("../a", "/a", "x/../y", "C:/dir", "dir\\a", ".Git/hooks/a", "x//a", "p/con.py", "x:y"):
        assert not safe(path)
    name = "src/semver/version.py"
    base = {name: "编码\r\nkeep\nlast".encode(), "tests/a.py": b"test"}
    changed = {name: "首行\nkeep\nnew\nend\n".encode()}
    delta = encode(base, changed)
    assert decode(CASES["S1"], base, delta) == changed
    for bad in (
        {"tests/a.py": [[0, 1, "pass"]]},
        {"src/semver/added.py": [[0, 0, "pass"]]},
        {name: [[1, 3, ""], [1, 2, "overlap"]]},
        {name: [[-1, 0, "negative"]]},
        {name: [[1, 4, "overflow"]]},
        {name: [[1, 1, ""]]},
    ):
        with pytest.raises(ValueError):
            decode(CASES["S1"], base, bad)


def test_tariff_and_decimal_cost_boundaries():
    # Beijing on a Wednesday, with a separate public holiday override.
    times = ["00:59", "01:00", "03:59", "04:00", "05:59", "06:00", "09:59", "10:00"]
    stamps = [datetime.fromisoformat(f"2026-12-30T{t}:00+00:00") for t in times]
    assert [tariff(t) for t in stamps] == ["offpeak", "peak", "peak", "offpeak"] * 2
    assert all(tariff(t, True) == "offpeak" for t in stamps)
    assert tariff(stamps[1].replace(day=26)) == "offpeak"
    sample = dict(hit=1000, miss=200, completion=100)
    assert fee(sample, "peak") == 124000
    assert fee(sample, "offpeak") == 62000


def test_valid_workspace_without_submission_is_recorded_separately():
    gold = dict(total=30, skipped=1, failed=0, errors=0, rc=0, suite="A", skip_id="x")
    row = dict(
        arm="mini", exit="LimitsExceeded", calls=[{}] * 8, patch={"file": []}, score=gold, out_of_scope=0
    )
    assert passed(row["score"], gold) and outcome(row, gold) == "limit"
    row["exit"] = "Submitted"
    assert outcome(row, gold) == "verified"
    for extra in (dict(errors=1), dict(failed=1), dict(total=29), dict(skip_id="y"), dict(suite="B")):
        assert outcome(row | {"score": gold | extra}, gold) == "tests_failed"
    assert outcome(row | {"out_of_scope": 1}, gold) == "scope"
    assert outcome(row | {"patch": {}}, gold) == "no_change"
    assert outcome(row | {"arm": "codepilot", "exit": "Proposed"}, gold) == "verified"


def test_archived_oss_pairs_are_real_usage_and_accounted_for():
    report = json.loads(REPORT.read_text("utf8"))
    audit(report)
    assert report["protocol_sha256"] == "6d040c4e5f6bfd6a39afa5a2cd39c94ebc7a47428502728857645ae537e9bf73"
    for row in report["rows"]:
        assert (row["candidate_sha256"] != digest({})) == bool(row["patch"])
        assert all(c["prompt"] > 100 and Decimal(c["cost_cny"]) > 0 for c in row["calls"])
    for arm in ARMS:
        group = [r for r in report["rows"] if r["arm"] == arm]
        summary = report["summary"][arm]
        assert summary["tasks"] == 10
        assert summary["calls"] == sum(len(r["calls"]) for r in group)
        assert summary["verified"] == sum(r["outcome"] == "verified" for r in group)
        assert Decimal(summary["cost_cny"]) == sum(Decimal(c["cost_cny"]) for r in group for c in r["calls"])


def test_workspace_check_keeps_the_cost_of_unsubmitted_and_failed_attempts():
    data = json.loads(REPORT.read_text("utf8"))
    pairs = compared(data)
    assert matrix(pairs, "submitted_and_verified") == {(False, True): 8, (False, False): 2}
    assert matrix(pairs, "workspace_verified") == {(True, True): 3, (False, True): 5, (False, False): 2}
    assert {k for k, p in pairs.items() if p["mini"]["workspace_verified"]} == {"M3", "M4", "H2"}
    assert {k for k, p in pairs.items() if not p["codepilot"]["workspace_verified"]} == {"H1", "S3"}
    assert sum(r["mini"]["has_edit"] for r in pairs.values()) == 4
    assert all(r["mini"]["status"] == "LimitsExceeded" for r in pairs.values())
    assert [sum(r[a]["calls"] for r in pairs.values()) for a in ARMS] == [80, 61]
    saved = {k: p["mini"]["cost"] - p["codepilot"]["cost"] for k, p in pairs.items()}
    assert sum(saved.values()) == Decimal("0.10134832")
    assert sum(saved.values()) - saved["H2"] == Decimal("0.02141400")
    assert data["settlement"]["within_one_fen"] and data["settlement"]["usage_cny"] == "0.73657728"
    assert (
        digest(REPORT.read_bytes().replace(b"\r\n", b"\n"))
        == "48f6a4f6346da84a2673dbd683bc13f92af26d5fee4950469571094543e837e6"
    )


@pytest.mark.parametrize(
    "field", ["calls", "patch", "total", "controls", "summary", "order", "token", "price"]
)
def test_oss_evidence_rejects_mismatched_records(field):
    data = json.loads(REPORT.read_text("utf8"))
    row = next(row for row in data["rows"] if row["outcome"] == "verified")
    if field == "calls":
        row["calls"].clear()
    elif field == "patch":
        row["patch"].clear()
    elif field == "total":
        row["score"]["total"] -= 1
    elif field == "controls":
        data["controls"][row["id"]]["before"]["failed"] = 0
    elif field == "summary":
        data["summary"]["mini"]["verified"] += 1
    elif field == "order":
        data["rows"].reverse()
    elif field == "token":
        row["calls"][0]["hit"] += 1
    elif field == "price":
        row["calls"][0]["cost_cny"] = "0"
    with pytest.raises(ValueError):
        audit(data)
