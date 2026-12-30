"""Validate recorded real comparisons offline. Never invoke a model or test container."""

from copy import deepcopy
from decimal import Decimal as D

import pytest
from bench import oss_reverse as replication
from bench import oss_transfer as study
from bench.oss_budget import original

PRIMARY_LOCK = "14325b95e3d4e533eb51d93526d6c6f6b4db64782c0cac6025c5106f11977ffe"
SECOND_LOCK = "3f1dd0c4ba56d225b90560073da3682bb3599d3fd6fadcace1d01e9eec647553"


def primary():
    return study.read(study.ARCHIVE)


def second():
    return study.read(replication.ARCHIVE)


def test_cases_pinned_before_product_revision_and_identical_old_issues():
    earlier = original()
    data = primary()
    assert data["protocol_sha256"] == PRIMARY_LOCK
    assert len(study.GROUPS["original"]) == 10
    assert len(study.GROUPS["transfer"]) == 6
    assert not set(study.GROUPS["original"]).intersection(study.GROUPS["transfer"])
    assert {v["project"] for v in study.CASES.values()} == {"humanize", "semver", "more", "arrow"}
    assert len({r["snapshot"] for r in data["controls"].values()}) == 16
    assert data["protocol"]["targets"] == ["H1", "S3"]
    for key in ("model", "max_calls", "max_tokens", "temperature", "image", "thinking", "price_url", "rates"):
        assert data["protocol"][key] == earlier["protocol"][key]
    assert data["protocol"]["max_calls"] == 8
    for label in study.GROUPS["original"]:
        assert data["controls"][label] == earlier["controls"][label]
        assert data["protocol"]["task_sha256"][label] == earlier["protocol"]["task_sha256"][label]
    assert {label for label, r in data["controls"].items() if r["before"]["failed"] > 0} == set(study.TASKS)


def test_primary_ledger_and_untuned_reverse_run():
    first, reverse = primary(), second()
    result = replication.paired(first, reverse)
    assert reverse["protocol_sha256"] == SECOND_LOCK
    assert reverse["protocol"]["order"] == first["protocol"]["order"][::-1]
    assert result["original"]["before"]["tasks"] == 20
    assert result["transfer"]["after"]["tasks"] == 12
    assert first["summary"]["original"]["gained"] == ["H1", "S3"]
    assert first["summary"]["original"]["lost"] == ["M3", "S2"]
    for data in (first, reverse):
        assert data["settlement"]["within_one_fen"] is True
        assert len(data["rows"]) == 32
        assert all(1 <= len(r["calls"]) <= 8 and not r["out_of_scope"] for r in data["rows"])
        for r in data["rows"]:
            assert r["revision"] == study.REVISIONS[r["arm"]]
            assert not r["calls"][0]["checks"]
            if r["arm"] == "before":
                assert not any(c["checks"] for c in r["calls"])
        for arm in study.ARMS:
            combined = data["summary"]["all"][arm]
            chunks = [data["summary"][grp][arm] for grp in study.GROUPS]
            assert all(
                sum(chunk[k] for chunk in chunks) == combined[k]
                for k in ("calls", "verified", "tasks", "hit", "miss", "completion")
            )
            assert sum(D(chunk["cost_cny"]) for chunk in chunks) == D(combined["cost_cny"])
    assert sum(D(result["all"][a]["cost_cny"]) for a in study.ARMS) <= 2


@pytest.mark.parametrize(
    "changed",
    [
        "extra",
        "case",
        "prompt",
        "model",
        "order",
        "price",
        "tokens",
        "hints",
        "first",
        "patch",
        "score",
        "revision",
        "settlement",
    ],
)
def test_reject_changed_evidence(changed):
    data = primary()
    row = next(r for r in data["rows"] if r["outcome"] == "verified" and r["arm"] == "before")
    last = row["calls"][-1]
    if changed == "extra":
        row["calls"] = [last] * 9
    elif changed == "case":
        data["controls"]["A1"]["snapshot"] = "bad"
    elif changed == "prompt":
        row["task_sha256"] = "0" * 64
    elif changed == "model":
        last["model"] = "other"
    elif changed == "order":
        data["rows"].reverse()
    elif changed == "price":
        last["cost_cny"] = "0.00000000"
    elif changed == "tokens":
        last["prompt"] += 1
    elif changed == "hints":
        last["checks"] = ["flow"]
    elif changed == "first":
        row["calls"][0]["request_sha256"] = "0" * 64
    elif changed == "patch":
        row["patch"] = {}
    elif changed == "score":
        row["score"]["failed"] = 1
    elif changed == "revision":
        row["revision"] = study.REVISIONS["after"]
    else:
        data["settlement"]["usage_cny"] = "1.00"
    with pytest.raises(ValueError):
        study.audit(data)


def test_extra_dependencies_and_links_do_not_mutate_frozen_suite():
    before = deepcopy(study.b.SPEC)
    args = study.b.PYTEST[:]
    with study.environment(arrow=True):
        assert study.b.SPEC["repos"]["arrow"]["repo"] == "arrow-py/arrow"
        assert len(study.b.SPEC["wheels"]) == len(before["wheels"]) + 3
        assert "pytest_mock.plugin" in study.b.PYTEST
    assert study.b.SPEC == before and study.b.PYTEST == args
    assert original()["protocol"]["max_calls"] == 8


def test_extended_snapshot_accepts_only_exact_tracked_examples(monkeypatch, tmp_path):
    def load(alias, body):
        entries = [
            ("120000", alias, b"1", body),
            ("100644", "docs/advanced/get_version.py", b"2", b"value=2"),
        ]

        def git(source, cmd, *args, **kwargs):
            if cmd == "ls-tree":
                return b"".join(
                    mode.encode()
                    + b" blob "
                    + oid
                    + b" "
                    + str(len(v)).encode()
                    + b"\t"
                    + path.encode()
                    + b"\0"
                    for mode, path, oid, v in entries
                )
            assert cmd == "cat-file"
            return b"".join(
                oid + b" blob " + str(len(v)).encode() + b"\n" + v + b"\n" for mode, path, oid, v in entries
            )

        monkeypatch.setattr(study.b, "git", git)
        return study.extended_tree(tmp_path, "sample")

    assert (
        load("tests/get_version.py", b"../docs/advanced/get_version.py")["tests/get_version.py"] == b"value=2"
    )
    with pytest.raises(ValueError, match="alias"):
        load("tests/dummy.py", b"../docs/advanced/get_version.py")
    with pytest.raises(ValueError, match="Redirected"):
        load("tests/get_version.py", b"../other.py")
    assert not list(tmp_path.iterdir())


def test_recorded_ledgers_and_supplemental_outputs_are_immutable():
    expected = {
        study.ARCHIVE: "c5edb1b07b2655842a1f1c68d9c809b96bd6356a1741436d2dff2ec49bd0a97f",
        replication.ARCHIVE: "1ba87ce6b2b1788cf92a62597b4c67d1155d1c1cbc220e21de485508230ad6ed",
        study.ARCHIVE.with_name(
            "v5-local-probes.json"
        ): "8ce502fff36152ccc8b97d466db9ac34456a79ea1248dbd6aa666366cc2c601b",
    }
    for path, checksum in expected.items():
        assert study.digest(path.read_bytes().replace(b"\r\n", b"\n")) == checksum


def test_two_phase_metrics_include_all_failures_and_real_usage():
    first, reverse = primary(), second()
    totals = replication.paired(first, reverse)
    expected = {
        "original": ((16, 118, "0.36771272"), (16, 117, "0.35342952")),
        "transfer": ((10, 83, "0.36782352"), (10, 79, "0.37300992")),
        "all": ((26, 201, "0.73553624"), (26, 196, "0.72643944")),
    }
    for group, pair in expected.items():
        for arm, result in zip(study.ARMS, pair, strict=True):
            score = totals[group][arm]
            assert (score["verified"], score["calls"], score["cost_cny"]) == result
            assert score["tasks"] == score["submitted"]
    assert reverse["summary"]["original"]["gained"] == ["H1", "S1"]
    assert reverse["summary"]["original"]["lost"] == ["M2", "M3"]
    for data in (first, reverse):
        assert {
            r["id"]
            for r in data["rows"]
            if r["id"] in study.GROUPS["transfer"] and r["outcome"] != "verified"
        } == {"H5"}
        current = {r["id"]: r for r in data["rows"] if r["arm"] == "after"}
        assert all(current[label]["outcome"] == "verified" for label in ("H1", "S3"))
        assert any("calendar" in req["checks"] for req in current["H1"]["calls"])
        assert any("fallback" in req["checks"] for req in current["S3"]["calls"])
        assert not any(req["checks"] for req in current["M3"]["calls"])
        assert current["M3"]["outcome"] == "tests_failed"


def test_probes_use_the_archived_candidates_and_separate_h4_control():
    from bench import check_local_cases as extra

    probes = study.read(study.ARCHIVE.with_name("v5-local-probes.json"))
    assert probes["post_hoc"] is True
    assert probes["script_sha256"] == study.digest(
        (study.HERE / "check_local_cases.py").read_bytes().replace(b"\r\n", b"\n")
    )
    items = probes["cases"]
    assert set(items) == set(extra.SUITES) == set(study.EXTRA["authoring_targets"] + study.GROUPS["transfer"])
    for key, details in items.items():
        assert details["test_sha256"] == study.digest(extra.SUITES[key].encode("utf8"))
        control = details["official"]
        assert details["base"]["failed"] > 0
        if key == "H4":
            assert control["failures"] == ["tests.test_extra_behavior::test_explicit_reference_time"]
            assert control["failures"][0] not in details["base"]["failures"]
        else:
            assert study.b.passed(control, control)

    for order, data in (("primary", primary()), ("reverse", second())):
        by_case = {(r["id"], r["arm"]): r for r in data["rows"]}
        for labels, expected in [
            (study.EXTRA["authoring_targets"], (37, 21, 37) if order == "primary" else (37, 25, 37)),
            (study.GROUPS["transfer"], (46, 42, 42) if order == "primary" else (46, 40, 42)),
        ]:
            counts = [sum(items[k]["official"]["total"] for k in labels)]
            for arm in study.ARMS:
                passed = 0
                for k in labels:
                    check = items[k][order][arm]
                    assert check["candidate_sha256"] == by_case[k, arm]["candidate_sha256"]
                    score = check["score"]
                    assert not score["errors"] and not score["skipped"]
                    assert all(
                        score[key] == items[k]["official"][key] for key in ("suite", "skip_id", "total")
                    )
                    assert score["rc"] == int(bool(score["failed"]))
                    passed += score["total"] - score["failed"]
                counts.append(passed)
            assert tuple(counts) == expected


@pytest.mark.parametrize("failure", ["mismatched-input", "overlap", "dropped", "changed-fee"])
def test_reverse_cannot_replace_the_wrong_pair(failure):
    data = second()
    if failure == "mismatched-input":
        for row in data["rows"][:2]:
            row["calls"][0]["request_sha256"] = "f" * 64
    elif failure == "overlap":
        data["started_at"] = primary()["started_at"]
    elif failure == "dropped":
        data["rows"].pop()
    else:
        data["rows"][-1]["calls"][-1]["cost_cny"] = "0.00000000"
    with pytest.raises(ValueError):
        replication.paired(primary(), data)
