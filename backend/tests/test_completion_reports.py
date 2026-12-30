"""Regression checks for the real-model reports. This module only reads synthetic archives."""

import json
import os
import re
from decimal import Decimal
from textwrap import dedent

import pytest
from bench import check_interfaces
from bench.audit_multifile import (
    BASELINE,
    COMPLETION,
    COMPLETION_EXAMPLES,
    COMPLETION_FOCUS,
    COMPLETION_STRESS,
    PILOT,
    audit,
    completion_study,
    paired_table,
    targets_table,
)
from bench.check_interfaces import (
    ARCHIVE,
    EXTRA,
    GUARDS,
    PRESERVE,
    PRESERVE_ARCHIVE,
    SUITES,
    audit_extra,
    expected_names,
    extra_table,
)
from bench.export_multifile import export
from bench.live_multifile import PairedMeter, publish_checkpoint, restore_checkpoint, trial
from bench.multifile_cases import CASES, HIDDEN, PUBLIC
from bench.multifile_metrics import FOCUS, RECOVERY_ARMS, canonical, prompt, schedule, summary
from codepilot.tools import TaskFailure
from codepilot.verification import counts, docker_cli, run_suite
from codepilot.workspaces import check_root
from test_live_repairs import response
from test_provider import KEY


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def reports():
    return [read(p) for p in (COMPLETION, COMPLETION_STRESS, COMPLETION_FOCUS)]


def test_live_runner_reproduces_all_thirty_initial_requests_with_no_external_provider(tmp_path):
    controls = read(BASELINE)
    seen = set()
    for path in (COMPLETION, COMPLETION_STRESS):
        report = read(path)
        name = report["experiment"]
        expected = {(r["id"], r["scenario"]): r["calls"][0]["request_sha256"] for r in report["rows"]}
        for case, scenario, arm in list(schedule(name))[::2]:

            def offline(request):
                assert all(path.encode() not in request.content for path in (HIDDEN, EXTRA, PRESERVE))
                return response()

            meter = PairedMeter("peak", Decimal(1), send=offline, experiment=name)
            row = trial(tmp_path / case.id / scenario, case, scenario, arm, meter, KEY, controls, {})
            assert row["outcome"] == "no_patch" and len(row["calls"]) == 1
            digest = row["calls"][0]["request_sha256"]
            assert digest == expected[case.id, scenario]
            seen.add(digest)
    assert len(seen) == 30


def test_last_call_recovery_is_counted_as_verified_and_both_attempts_are_charged():
    data = read(COMPLETION_FOCUS)
    row = next(
        r for r in data["rows"] if (r["id"], r["scenario"], r["arm"]) == ("routes", "runbook", "after")
    )
    assert len(row["calls"]) == 8 and row["submitted"] and row["verified"]
    assert row["trace"][6]["rejection"] == "unchanged"
    assert row["calls"][6]["last_lookup_hint"]
    assert row["calls"][7]["final_hint"] and row["calls"][7]["retry_hint"]
    assert all(
        c["returned_tools"] == ["propose_patch"] and Decimal(c["cost_cny"]) > 0 for c in row["calls"][6:]
    )
    assert row["verification"]["after"]["passed"] == 8
    assert row["changed"] == ["registry.py", "segments.py"]


def test_seven_workbench_samples_match_original_prompts_and_keep_all_suites_outside(tmp_path):
    dest = tmp_path / "seven"
    export(dest, focus=True)
    with pytest.raises(FileExistsError):
        export(dest, focus=True)
    folders = {f"{k}-{s}" for k, s in FOCUS}
    for name in ("projects", "holdouts", "supplements", "preservation"):
        assert {p.name for p in (dest / name).iterdir()} == folders
    text = (dest / "README.md").read_text(encoding="utf8")
    questions = re.findall(r"```text\n(.*?)\n```", text, flags=re.S)
    assert len(questions) == len(FOCUS)
    for key, scenario in FOCUS:
        case = next(c for c in CASES if c.id == key)
        folder = f"{key}-{scenario}"
        project = dest / "projects" / folder
        assert check_root(str(project)) == project
        assert prompt(case, scenario) in questions and f"projects/{folder}" in text
        assert {
            p.relative_to(project).as_posix(): p.read_bytes() for p in project.rglob("*") if p.is_file()
        } == case.tree()
        assert (dest / "holdouts" / folder / HIDDEN).read_bytes() == case.tree(include_hidden=True)[HIDDEN]
        assert (dest / "supplements" / folder / EXTRA).read_bytes() == dedent(SUITES[key]).encode()
        assert (dest / "preservation" / folder / PRESERVE).read_bytes() == dedent(GUARDS[key]).encode()
        snapshot_case, tree = check_interfaces.project_snapshot(project)
        assert snapshot_case == case
        assert tree == {**case.tree(include_hidden=True), EXTRA: dedent(SUITES[key]).encode()}
        strict_case, strict_tree = check_interfaces.project_snapshot(project, preserve=True)
        assert strict_case == case and strict_tree == {**tree, PRESERVE: dedent(GUARDS[key]).encode()}


@pytest.mark.parametrize("target", [PUBLIC, "compat/bridge.py", "segments.py"])
def test_manual_check_rejects_unrecognized_or_unsafe_input_before_docker(tmp_path, target, monkeypatch):
    export(tmp_path / "cases", focus=True)
    project = tmp_path / "cases" / "projects" / "routes-regular"
    (project / target).write_bytes(b"\0")
    monkeypatch.setattr(check_interfaces, "docker_cli", lambda *args: pytest.fail("Unexpected Docker"))
    with pytest.raises(TaskFailure if target == "segments.py" else ValueError):
        check_interfaces.check_project(project, read(BASELINE))


@pytest.mark.parametrize("preserve", [False, True])
def test_retest_uses_frozen_suites_and_fails_closed_on_changes_or_missing_results(
    tmp_path, monkeypatch, preserve
):
    export(tmp_path / "cases", focus=True)
    project = tmp_path / "cases" / "projects" / "routes-regular"
    controls = read(BASELINE)
    image = controls["image"]
    monkeypatch.setattr(check_interfaces, "docker_cli", lambda _: ([], image))
    (project / "acceptance").mkdir()
    for path in (EXTRA, HIDDEN, PRESERVE, "unrelated.py"):
        (project / path).write_text("raise RuntimeError('untrusted project code')", encoding="utf8")
    case, expected = check_interfaces.project_snapshot(project, preserve=preserve)
    added = {EXTRA, PRESERVE} if preserve else {EXTRA}
    assert set(expected) == set(case.tree(include_hidden=True)) | added
    assert expected[EXTRA] == dedent(SUITES[case.id]).encode()
    assert expected[HIDDEN] == case.tree(include_hidden=True)[HIDDEN]
    keys = check_interfaces.inventory(case) | {(EXTRA, n) for n in expected_names(case.id)}
    if preserve:
        assert expected[PRESERVE] == dedent(GUARDS[case.id]).encode()
        keys.update((PRESERVE, n) for n in expected_names(case.id, True))
    verdict = dict.fromkeys(keys, "pass")

    def simulate(cli, actual, folder, tree, tests, secrets):
        assert actual == image and tree == expected and secrets == ()
        assert set(tests) == {PUBLIC, HIDDEN} | added
        return verdict

    def verify():
        return check_interfaces.check_project(project, controls, preserve=preserve)

    monkeypatch.setattr(check_interfaces, "run_suite", simulate)
    passed, message = verify()
    size = 14 if preserve else 12
    assert passed and f"{size}/{size}" in message
    key = (PRESERVE, "Preserve.test_root") if preserve else (HIDDEN, "Checks.test_choose")
    verdict[key] = "fail"
    passed, message = verify()
    assert not passed and f"{size - 1}/{size}" in message and key[1] in message
    assert ("原有行为回归测试 1/2" if preserve else "隐藏测试 4/5") in message
    verdict[key] = "skip"
    with pytest.raises(ValueError, match="跳过"):
        verify()
    verdict.pop(key)
    with pytest.raises(ValueError, match="缺少"):
        verify()
    verdict[key] = "pass"

    def change_during_run(*args):
        (project / "registry.py").write_text("# changed", encoding="utf8")
        return simulate(*args)

    monkeypatch.setattr(check_interfaces, "run_suite", change_during_run)
    with pytest.raises(ValueError, match="已变化"):
        verify()


@pytest.mark.skipif(os.getenv("CODEPILOT_VERIFY_DOCKER") != "1", reason="opt in to local Docker integration")
def test_workbench_exports_support_all_fourteen_checks_together(tmp_path):
    dest = tmp_path / "seven"
    export(dest, focus=True)
    cli, image = docker_cli(tmp_path / "config")
    for case in CASES:
        if case.id not in SUITES:
            continue
        name = case.id + "-regular"
        project = dest / "projects" / name
        tests = {
            PUBLIC: (project / PUBLIC).read_bytes(),
            HIDDEN: (dest / "holdouts" / name / HIDDEN).read_bytes(),
            EXTRA: (dest / "supplements" / name / EXTRA).read_bytes(),
            PRESERVE: (dest / "preservation" / name / PRESERVE).read_bytes(),
        }
        for variant in ("original", "partial", "reference"):
            tree = {**case.tree(variant), **tests}
            results = run_suite(cli, image, tmp_path / name / variant, tree, sorted(tests), ())
            totals = counts(results)
            assert totals.total == 14 and totals.acceptance == 11 and not totals.skipped
            assert (totals.passed == 14) == (variant == "reference")
            assert all(results[PRESERVE, n] == "pass" for n in expected_names(case.id, True))
            if variant == "partial":
                assert totals.passed - totals.acceptance_passed == 3


def test_seven_are_a_subset_and_repeats_and_pilot_never_inflate_the_primary_result():
    main, stress, focus = reports()
    pilot = read(PILOT)
    examples = read(COMPLETION_EXAMPLES)
    study = completion_study(main, stress, focus, pilot, examples, read(BASELINE))
    text = COMPLETION.with_suffix(".md").read_text(encoding="utf8")
    assert targets_table(study) in text
    assert all(paired_table(d) in text for d in (main, stress, focus, pilot, examples))
    followup = study["examples"]
    for arm in RECOVERY_ARMS:
        assert followup["full"][arm]["tasks"] == 12
        assert followup["original_seven"][arm]["tasks"] == 7
        assert followup["remaining"][arm]["tasks"] == 5
    assert followup["full"]["before"]["example_tasks"] == 0
    assert 0 < followup["full"]["after"]["example_tasks"] <= 12
    assert {(t["id"], t["scenario"]) for t in study["targets"]} == FOCUS
    assert sum(t["previous"] == "budget" for t in study["targets"]) == 2
    for name, size in (
        ("full", 30),
        ("original_seven", 7),
        ("remaining", 23),
        ("extra", 14),
        ("all_seven", 21),
        ("former_budget", 6),
        ("former_hidden", 15),
        ("pilot", 20),
    ):
        group = study[name]
        transitions = group["paired"]
        assert sum(transitions.values()) == size
        assert group["before"]["verified"] == transitions["both"] + transitions["lost"]
        assert group["after"]["verified"] == transitions["both"] + transitions["gained"]
        for arm in RECOVERY_ARMS:
            stats = group[arm]
            assert stats["tasks"] == size
            assert stats["no_proposal_at_limit"] <= stats["at_limit"]
            assert stats["hidden_failures"] <= size - stats["verified"]
    for arm in RECOVERY_ARMS:
        for key in ("verified", "calls", "cost_cny", "hidden_failures", "no_proposal_at_limit"):
            primary = Decimal(study["full"][arm][key])
            first_seven = Decimal(study["original_seven"][arm][key])
            all_seven = Decimal(study["all_seven"][arm][key])
            assert primary == first_seven + Decimal(study["remaining"][arm][key])
            assert all_seven == first_seven + Decimal(study["extra"][arm][key])
            assert all_seven == sum(Decimal(study[g][arm][key]) for g in ("former_budget", "former_hidden"))
            if key in ("verified", "calls", "cost_cny"):
                assert all_seven == sum(Decimal(t[arm][key]) for t in study["targets"])


@pytest.mark.parametrize("busy", [1, 7])
def test_checkpoint_retries_only_the_rename_and_leaves_a_complete_fallback(tmp_path, monkeypatch, busy):
    source, destination = tmp_path / "pending", tmp_path / "report.json"
    source.write_text("new", encoding="utf8")
    destination.write_text("previous", encoding="utf8")
    replace = type(source).replace
    attempts = []

    def blocked(path, target):
        attempts.append(path)
        if len(attempts) <= busy:
            raise PermissionError("sharing violation")
        return replace(path, target)

    monkeypatch.setattr(type(source), "replace", blocked)
    monkeypatch.setattr("bench.live_multifile.time.sleep", lambda delay: None)
    if busy == 1:
        publish_checkpoint(source, destination)
        assert destination.read_text(encoding="utf8") == "new"
        assert attempts == [source] * 2
    else:
        with pytest.raises(PermissionError):
            publish_checkpoint(source, destination)
        assert source.read_text(encoding="utf8") == "new"
        assert destination.read_text(encoding="utf8") == "previous"
        assert attempts == [source] * 7


def test_resume_only_the_exact_successor_of_the_published_result(tmp_path):
    controls, saved = read(BASELINE), read(PILOT)
    path = tmp_path / ("progress.pending-" + "1" * 32)
    previous = path.with_suffix(".json")
    name, budget = saved["experiment"], Decimal(saved["budget_cny"])

    def prefix(n):
        data = {
            k: v
            for k, v in saved.items()
            if k not in ("balance_samples", "network_stops", "balance_base_cny", "finished_at")
        }
        rows = saved["rows"][:n]
        cost = sum(Decimal(c["cost_cny"]) for row in rows for c in row["calls"])
        data.update(
            complete=False,
            rows=rows,
            candidates={r["patch_sha256"]: saved["candidates"][r["patch_sha256"]] for r in rows},
            cost_cny=f"{cost:.8f}",
            summary=summary(rows, "peak", name),
        )
        return data

    def restore(source):
        meter = PairedMeter("peak", budget, send=lambda req: pytest.fail("No inference"), experiment=name)
        return restore_checkpoint(source, controls, meter, name, budget), meter

    before, latest = prefix(1), prefix(2)
    path.write_text(json.dumps(latest), encoding="utf8")
    previous.write_text(json.dumps(before), encoding="utf8")
    data, meter = restore(path)
    assert data["rows"] == latest["rows"] and data["save_stops"] == [2]
    assert "network_stops" not in data and data["balance_base_cny"] == latest["cost_cny"]
    assert meter.records == [c for r in latest["rows"] for c in r["calls"]]
    assert meter.spent == int(Decimal(latest["cost_cny"]) * 100_000_000)
    with pytest.raises(ValueError, match="Incomplete"):
        restore(previous)
    previous.write_text(json.dumps(latest), encoding="utf8")
    with pytest.raises(ValueError, match="extend"):
        restore(path)


def test_pending_final_row_is_recoverable_with_no_remaining_inference(tmp_path, monkeypatch):
    from bench import live_multifile

    controls, final = read(BASELINE), read(COMPLETION_STRESS)
    name = final["experiment"]
    path = tmp_path / ("last.pending-" + "2" * 32)
    published = path.with_suffix(".json")
    final["complete"] = False
    final.pop("finished_at")
    final.pop("balance_samples", None)
    path.write_text(json.dumps(final), encoding="utf8")
    rows = final["rows"][:-1]
    fee = sum(Decimal(c["cost_cny"]) for row in rows for c in row["calls"])
    previous = dict(
        final,
        rows=rows,
        summary=summary(rows, final["tariff"], name),
        cost_cny=f"{fee:.8f}",
        candidates={
            r["patch_sha256"]: final["candidates"][r["patch_sha256"]] for r in rows if r["submitted"]
        },
    )
    published.write_text(json.dumps(previous), encoding="utf8")
    budget = Decimal(final["budget_cny"])
    meter = PairedMeter(
        final["tariff"], budget, send=lambda req: pytest.fail("No inference"), experiment=name
    )
    data = restore_checkpoint(path, controls, meter, name, budget)
    assert len(data["rows"]) == len(list(schedule(name))) == data["save_stops"][-1]
    assert meter.spent == int(Decimal(final["cost_cny"]) * 100_000_000)
    assert [c for row in final["rows"] for c in row["calls"]] == meter.records
    with pytest.raises(ValueError, match="Missing trial"):
        audit(dict(final, interrupted={}), controls, checkpoint=True)

    monkeypatch.delenv(live_multifile.DEEPSEEK.env, raising=False)
    for attr in ("docker_cli", "trial", "balance", "settle"):
        monkeypatch.setattr(live_multifile, attr, lambda *args: pytest.fail("Must stay offline"))
    out = tmp_path / "recovered.json"
    live_multifile.run(out, final["tariff"], budget, name, resume_from=path)
    recovered = read(out)
    assert audit(recovered, controls)["cost_cny"] == final["cost_cny"]
    assert recovered["rows"] == final["rows"] and read(published) == previous
    assert recovered["balance_base_cny"] == final["cost_cny"]
    with pytest.raises(ValueError, match="new output"):
        live_multifile.run(out, final["tariff"], budget, name, resume_from=path)


def test_all_billable_calls_count_including_interrupted_attempts():
    main, stress, focus = reports()
    pilot = read(PILOT)
    examples = read(COMPLETION_EXAMPLES)
    study = completion_study(main, stress, focus, pilot, examples, read(BASELINE))
    for documents, total in (
        ([main, stress, focus], study),
        ([main, stress, focus, pilot, examples], study["development_total"]),
    ):
        calls = [c for d in documents for r in d["rows"] for c in r["calls"]]
        stops = [c for d in documents for s in d.get("network_stops", []) for c in s["calls"]]
        assert total["interrupted_requests"] == len(stops)
        assert total["calls"] == len(calls) + len(stops)
        assert Decimal(total["interrupted_cny"]) == sum(Decimal(c["cost_cny"]) for c in stops)
        amount = sum(4 * c["hit"] + 200 * c["miss"] + 800 * c["completion"] for c in calls + stops)
        assert Decimal(total["cost_cny"]) == Decimal(amount) / 100_000_000
        assert all(d["tariff"] == "peak" for d in documents)
        assert all("arguments" not in c and "messages" not in c and "content" not in c for c in calls + stops)
    assert Decimal(study["development_total"]["cost_cny"]) <= 2
    assert study["pilot"]["usage"]["requests"] == 200
    assert study["pilot"]["usage"]["cost_cny"] == "0.44909860"


@pytest.mark.parametrize("field", ["interface_hint", "final_hint", "retry_hint", "price", "read_id", "gap"])
def test_pilot_audit_rejects_forged_evidence_and_missing_interrupted_usage(field):
    pilot = read(PILOT)
    row = pilot["rows"][0]
    if field == "price":
        pilot["network_stops"][0]["calls"][0]["cost_cny"] = "0"
    elif field == "gap":
        pilot.pop("network_stops")
    elif field == "read_id":
        op = next(op for s in row["trace"] for op in s["ops"] if "read_id" in op)
        op["read_id"] = 1000
    else:
        row["calls"][0][field] = True
    with pytest.raises(ValueError):
        audit(pilot, read(BASELINE))


def test_independent_api_checks_cannot_improve_the_primary_score_or_drop_candidates():
    controls, data, formal = read(BASELINE), read(ARCHIVE), [*reports(), read(COMPLETION_EXAMPLES)]
    assert set(SUITES) == {case for case, _ in FOCUS}
    assert all(len(expected_names(case)) == 4 for case in SUITES)
    totals = audit_extra(data, controls, formal)
    extended = audit_extra(data, controls, formal, preserved=read(PRESERVE_ARCHIVE))
    lines = extra_table(extended).splitlines()
    assert extra_table(totals) == "\n".join(line.rsplit("|", 2)[0] + "|" for line in lines)
    for cohort, count in (("formal", 21), ("examples", 7)):
        for arm in RECOVERY_ARMS:
            entry = totals[cohort][arm]
            assert entry["tasks"] == count
            assert entry["also_passed"] <= entry["verified"]
            for key in ("tasks", "verified", "also_passed"):
                assert entry[key] == sum(v[key] for v in entry["by_case"].values())
    with pytest.raises(ValueError, match="report order"):
        audit_extra(data, controls, formal[::-1])
    repeated = dict(formal[2], rows=formal[2]["rows"] * 2)
    with pytest.raises(ValueError, match="coverage"):
        audit_extra(data, controls, [*formal[:2], repeated, formal[3]])
    data["cases"]["routes"].pop("partial")
    with pytest.raises(ValueError, match="Missing candidate"):
        audit_extra(data, controls, formal)


def test_preservation_requires_untreated_green_controls_and_includes_every_proposal():
    controls, api, documents = read(BASELINE), read(ARCHIVE), [*reports(), read(COMPLETION_EXAMPLES)]
    guards = read(PRESERVE_ARCHIVE)
    assert GUARDS.keys() == SUITES.keys()
    assert all(len(expected_names(case, True)) == 2 for case in GUARDS)
    totals = audit_extra(api, controls, documents, preserved=guards)
    assert extra_table(totals) in COMPLETION.with_suffix(".md").read_text(encoding="utf8")
    for key, before, after in (("formal", 5, 10), ("examples", 2, 4)):
        for arm, score in (("before", before), ("after", after)):
            stats = totals[key][arm]
            assert score == stats["preserved"] <= stats["also_passed"] <= stats["verified"]
            assert score == sum(row["preserved"] for row in stats["by_case"].values())
    for case in SUITES:
        assert guards["cases"][case].keys() == api["cases"][case].keys()
    guards["cases"]["routes"]["original"] = ["Preserve.test_root"]
    with pytest.raises(ValueError, match="before editing"):
        audit_extra(api, controls, documents, preserved=guards)
    guards = read(PRESERVE_ARCHIVE)
    guards["cases"]["csv"].popitem()
    with pytest.raises(ValueError, match="Missing candidate"):
        audit_extra(api, controls, documents, preserved=guards)
    with pytest.raises(ValueError, match="Wrong test suite"):
        audit_extra(api, controls, documents, preserved=api)


def reviewed_examples():
    """Keep post-experiment corrections out of inference, score computation and the original candidates."""
    archive = read(COMPLETION_EXAMPLES)
    api, guards = read(ARCHIVE)["cases"], read(PRESERVE_ARCHIVE)["cases"]
    review = read(COMPLETION.with_name("v5-completion-review.json"))
    assert review["stage"] == "manual_review_after_scoring" and review["model_calls"] == 0
    assert review["origin"] == COMPLETION_EXAMPLES.name
    changes = {(c["id"], c["scenario"]): c for c in review["corrections"]}
    assert len(changes) == len(review["corrections"]) == 4
    assert len(changes.keys() & FOCUS) == 3
    cases = {c.id: c for c in CASES if c.id in GUARDS}
    for row in archive["rows"]:
        if row["arm"] != "after" or row["id"] not in cases:
            continue
        case = cases[row["id"]]
        key = row["patch_sha256"]
        candidate = archive["candidates"][key]
        assert row["verified"] and canonical(candidate) == key and candidate.keys() <= case.files.keys()
        assert all(isinstance(v, str) for v in candidate.values())
        amendment = changes.pop((case.id, row["scenario"]), None)
        assert bool(amendment) == bool(api[case.id][key] or guards[case.id][key])
        if amendment:
            assert amendment["source_sha256"] == key
            assert amendment["files"].keys() <= candidate.keys()
            assert all(candidate[path] != body for path, body in amendment["files"].items())
        yield case, row["scenario"], candidate, amendment["files"] if amendment else {}
    assert not changes


def test_review_corrections_are_only_for_the_failed_candidates_and_do_not_change_archived_scores():
    examples = list(reviewed_examples())
    assert len(examples) == 9
    assert {(case.id, name) for case, name, _, edits in examples if edits} == {
        ("csv", "regular"),
        ("csv", "repeat"),
        ("csv", "runbook"),
        ("routes", "repeat"),
    }


@pytest.mark.skipif(os.getenv("CODEPILOT_VERIFY_DOCKER") != "1", reason="opt in to local Docker integration")
def test_reviewed_copies_in_offline_docker_reproduce_the_regressions_and_pass_all_fourteen(tmp_path):
    controls = read(BASELINE)
    for case, scenario, proposal, correction in reviewed_examples():
        if (case.id, scenario) not in FOCUS and not correction:
            continue
        sample = tmp_path / f"{case.id}-{scenario}"
        for path, content in case.tree().items():
            target = sample / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(proposal[path].encode() if path in proposal else content)
        passed, text = check_interfaces.check_project(sample, controls, preserve=True)
        assert passed == (not correction)
        if correction:
            assert "Preserve.test_" in text
            for path, content in correction.items():
                (sample / path).write_bytes(content.encode())
            passed, text = check_interfaces.check_project(sample, controls, preserve=True)
        assert passed and "14/14" in text
