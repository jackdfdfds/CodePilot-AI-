"""Extra original-API tests for archived proposals. Never imported by the live runner."""

import argparse
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from textwrap import dedent

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from bench.audit_multifile import (  # noqa: E402
    COMPLETION,
    COMPLETION_EXAMPLES,
    COMPLETION_FOCUS,
    COMPLETION_STRESS,
    compare_completion,
    compare_examples,
)
from bench.check_multifile import BASELINE, IMPL, check, inventory, validate  # noqa: E402
from bench.multifile_cases import CASES, HIDDEN, PUBLIC  # noqa: E402
from bench.multifile_metrics import FOCUS, RECOVERY_ARMS, canonical  # noqa: E402
from codepilot.schema import ServiceError  # noqa: E402
from codepilot.tools import TaskFailure  # noqa: E402
from codepilot.verification import NotVerified, docker_cli, run_suite  # noqa: E402
from codepilot.workspaces import MAX_FILE_BYTES, check_root, checked_bytes, source_text  # noqa: E402

ARCHIVE = BASELINE.with_name("v5-completion-interfaces.json")
EXTRA = "acceptance/test_original_api.py"
PRESERVE_ARCHIVE = BASELINE.with_name("v5-completion-preservation.json")
PRESERVE = "acceptance/test_preservation.py"
# Use original call shapes and fresh examples. The eight primary checks are
# unchanged. None of these test bodies or their outputs go to a provider.
SUITES = {
    "orders": r"""
        import unittest
        from ledger import may_book
        from orders import process
        from stock import take, release

        class OriginalAPI(unittest.TestCase):
            def test_eligibility(self):
                ledger = {"closed": None, "busy": {"tea": 1}}
                for key in ("busy", "new", "closed"):
                    self.assertEqual(may_book(ledger, key), key == "new")

            def test_atomic_retry(self):
                stock = {"tea": 6, "rice": 3}
                self.assertIsNone(take(stock, [("tea", 1), ("rice", 2), ("rice", 2)]))
                self.assertEqual(stock, {"tea": 6, "rice": 3})
                self.assertEqual(take(stock, [("rice", 2), ("tea", 2), ("rice", 1)]), {"rice": 3, "tea": 2})
                self.assertEqual(stock, {"tea": 4, "rice": 0})

            def test_release(self):
                stock = {"tea": 4, "rice": 5}
                release(stock, {"rice": 2})
                self.assertEqual(stock, {"tea": 4, "rice": 7})

            def test_lifecycle(self):
                events = [("cancel", 3, []), ("book", 3, [("tea", 8)]), ("book", 3, [("tea", 1)]),
                          ("book", 4, [("tea", 2)]), ("cancel", 3, []), ("cancel", 3, []),
                          ("book", 3, [("tea", 3)])]
                self.assertEqual(process({"tea": 7}, events), {"tea": 5})
    """,
    "csv": r'''
        import unittest
        from columns import convert
        from importer import load
        from rows import records

        class OriginalAPI(unittest.TestCase):
            def test_direct_zero(self):
                self.assertEqual(convert(["\ufeff QTy ", "\tID "], [" 0 ", " 007 "]), {"qty": 0, "id": " 007 "})

            def test_direct_blank(self):
                self.assertEqual(convert(["Title", " qTy\t"], ["0", "\t "]), {"title": "0", "qty": None})

            def test_logical_records(self):
                text = 'Name,Type\r\n"a\n\nb","c,""d"""\r\n\r\n'
                self.assertEqual(records(text), [["Name", "Type"], ["a\n\nb", 'c,"d"']])

            def test_quoted_header(self):
                text = '\ufeff" QTY ","Full, Name"\r\n12,"Ann, A"\r\n'
                self.assertEqual(load(text), [{"qty": 12, "full, name": "Ann, A"}])
    ''',
    "routes": r"""
        import unittest
        from registry import choose
        from segments import split_path
        from dispatch import resolve

        class OriginalAPI(unittest.TestCase):
            def test_original_pairs(self):
                first = ("/:a/:b/:c", {"a": "p", "b": "q", "c": "r"})
                best = ("/p/q/:name", {"name": "r"})
                last = ("/p/:x/:y", {"x": "q", "y": "r"})
                self.assertEqual(choose([first, best, last]), best)
                self.assertIsNone(choose([]))

            def test_stable_ties(self):
                a = ("/:user/info", {"user": "list"})
                b = ("/list/:kind", {"kind": "info"})
                self.assertEqual(choose([a, b]), a)
                self.assertEqual(choose([b, a]), b)

            def test_decoding(self):
                self.assertEqual(split_path("/a+b/%252B/x%2fy/"), ["a+b", "%2B", "x/y"])

            def test_integration(self):
                patterns = ["/:user/:page", "/me/:tab", "/:user/resume"]
                self.assertEqual(resolve(patterns, "/me/%72esume/"), ("/me/:tab", {"tab": "resume"}))
    """,
}


# These probes cover behavior that worked even before the bug fix. Keep them
# separate from both earlier scores and require green untreated controls.
GUARDS = {
    "orders": r"""
        import unittest
        from orders import process
        from stock import take

        class Preserve(unittest.TestCase):
            def test_exact_stock(self):
                stock = {"beans": 4, "rice": 1}
                self.assertEqual(take(stock, [("beans", 4)]), {"beans": 4})
                self.assertEqual(stock, {"beans": 0, "rice": 1})

            def test_unknown_cancel_does_not_block_booking(self):
                stock = {"plums": 3}
                events = [("cancel", 0, []), ("book", 0, [("plums", 1)])]
                self.assertEqual(process(stock, events), {"plums": 2})
                self.assertEqual(stock, {"plums": 3})
    """,
    "csv": r"""
        import unittest
        from importer import load
        from rows import records

        class Preserve(unittest.TestCase):
            def test_empty_fields_are_a_record(self):
                self.assertEqual(records('\n,\r\n\n'), [['', '']])

            def test_space_fields_are_data(self):
                self.assertEqual(load('name,tag\n  , \n\n'), [{'name': '  ', 'tag': ' '}])
    """,
    "routes": r"""
        import unittest
        from dispatch import resolve

        class Preserve(unittest.TestCase):
            def test_root(self):
                self.assertEqual(resolve(['/'], '/'), ('/', {}))
                self.assertEqual(resolve(['/home', '/'], '///'), ('/', {}))

            def test_internal_empty_segment(self):
                self.assertEqual(resolve(['/p/q', '/p//q'], '/p//q/'), ('/p//q', {}))
    """,
}


def expected_names(case_id, preserve=False):
    prefix, tests = ("Preserve.", GUARDS) if preserve else ("OriginalAPI.", SUITES)
    return {prefix + name for name in re.findall(r"def (test_\w+)\(self\)", tests[case_id])}


def project_snapshot(project, *, preserve=False):
    """Identify an export by its frozen public tests. Never import the project or copy its own holdouts."""
    root = check_root(str(project.absolute()))
    public = checked_bytes(root, PUBLIC, None, MAX_FILE_BYTES)
    matches = [case for case in CASES if case.id in SUITES and public == case.tree()[PUBLIC]]
    check(len(matches) == 1, "未识别的样例或公开测试已改动。请选择导出的订单、CSV 或路由项目。")
    case = matches[0]
    tree = case.tree(include_hidden=True)
    for name, original in tree.items():
        if name == HIDDEN:
            continue
        raw = checked_bytes(root, name, None, MAX_FILE_BYTES)
        if name in case.files:
            source_text(raw, None)
            tree[name] = raw
        else:
            check(raw == original, "公开测试或兼容文件已改动，请使用原始样例。")
    tree[EXTRA] = dedent(SUITES[case.id]).encode()
    if preserve:
        tree[PRESERVE] = dedent(GUARDS[case.id]).encode()
    return case, tree


def check_project(project, controls, *, preserve=False):
    """Score a local export after manual edits without modifying the workspace or any live report."""
    case, tree = project_snapshot(project, preserve=preserve)
    groups = {PUBLIC: "公开测试", HIDDEN: "隐藏测试", EXTRA: "补充接口测试"}
    expected = inventory(case) | {(EXTRA, name) for name in expected_names(case.id)}
    if preserve:
        groups[PRESERVE] = "原有行为回归测试"
        expected.update((PRESERVE, name) for name in expected_names(case.id, True))
    with tempfile.TemporaryDirectory(prefix="cp-retest-") as tmp:
        root = Path(tmp).resolve()
        cli, image = docker_cli(root / "config")
        check(image == controls["image"], "Unexpected test image")
        verdict = run_suite(cli, image, root / "sample", tree, sorted(groups), ())
    check(verdict.keys() == expected and "skip" not in verdict.values(), "缺少测试结果或存在跳过用例。")
    check(project_snapshot(project, preserve=preserve) == (case, tree), "验证期间文件已变化，请重新验证。")
    lines = [f"{case.id} · {list(verdict.values()).count('pass')}/{len(expected)}"]
    for path, label in groups.items():
        names = {n for p, n in expected if p == path}
        failed = sorted(n for n in names if verdict[path, n] != "pass")
        suffix = " · " + "、".join(failed) if failed else ""
        lines.append(f"{label} {len(names) - len(failed)}/{len(names)}{suffix}")
    return all(v == "pass" for v in verdict.values()), "\n".join(lines)


def check_controls(outcomes, preserve):
    if preserve:
        check(all(outcomes[key] == [] for key in IMPL), "A preservation check fails before editing")
    else:
        check(outcomes["original"] and outcomes["partial"] and not outcomes["reference"], "Invalid controls")


def evaluate(controls, candidates, *, preserve=False):
    """Confirm the controls, then test each distinct patch once in a different container."""
    path, suites, count = (PRESERVE, GUARDS, 2) if preserve else (EXTRA, SUITES, 4)
    results = {"tests_sha256": canonical(suites), "image": controls["image"], "cases": {}}
    with tempfile.TemporaryDirectory(prefix="cp-interfaces-") as tmp:
        root = Path(tmp).resolve()
        cli, image = docker_cli(root / "config")
        check(image == controls["image"], "Unexpected test image")
        for case in CASES:
            if case.id not in suites:
                continue
            tests = dedent(suites[case.id]).encode()
            outcomes = {}
            variants = candidates.get(case.id, {})
            for index, key in enumerate([*IMPL, *sorted(variants)]):
                tree = case.tree(key if key in IMPL else "original")
                if key in variants:
                    tree.update({name: body.encode() for name, body in variants[key].items()})
                tree[path] = tests
                verdict = run_suite(cli, image, root / case.id / str(index), tree, [path], ())
                check(
                    len(verdict) == count
                    and verdict.keys() == {(path, n) for n in expected_names(case.id, preserve)}
                    and all(v != "skip" for v in verdict.values()),
                    "Invalid extra tests",
                )
                outcomes[key] = sorted(name for (_, name), value in verdict.items() if value != "pass")
            check_controls(outcomes, preserve)
            results["cases"][case.id] = outcomes
            print(f"{case.id}: checked three controls and {len(variants)} candidates", flush=True)
    return results


def inputs(reports):
    candidates = {case: {} for case in SUITES}
    for report in reports:
        for row in report["rows"]:
            if row["id"] in candidates and "patch_sha256" in row:
                key = row["patch_sha256"]
                candidates[row["id"]][key] = report["candidates"][key]
    return candidates


def validate_archive(data, controls, candidates, *, preserve=False):
    suites = GUARDS if preserve else SUITES
    check(
        data["image"] == controls["image"] and data["tests_sha256"] == canonical(suites), "Wrong test suite"
    )
    check(data["cases"].keys() == candidates.keys() == suites.keys(), "Incorrect extra cohort")
    for case, variants in candidates.items():
        outcomes = data["cases"][case]
        check(outcomes.keys() == set(IMPL) | variants.keys(), "Missing candidate or control")
        check_controls(outcomes, preserve)
        for failures in outcomes.values():
            check(failures == sorted(set(failures)), "Duplicate failed tests")
            check(set(failures) <= expected_names(case, preserve), "Unknown test")


def audit_extra(data, controls, reports, *, preserved=None):
    check(
        [d.get("experiment") for d in reports]
        == ["contracts", "contracts-stress", "contracts-focus", "contracts-examples"],
        "Wrong report order",
    )
    candidates = inputs(reports)
    validate_archive(data, controls, candidates)
    if preserved is not None:
        validate_archive(preserved, controls, candidates, preserve=True)

    def counts(group):
        passed = [r for r in group if r["verified"]]
        strict = [r for r in passed if not data["cases"][r["id"]][r["patch_sha256"]]]
        stats = dict(tasks=len(group), verified=len(passed), also_passed=len(strict))
        if preserved is not None:
            stats["preserved"] = sum(not preserved["cases"][r["id"]][r["patch_sha256"]] for r in strict)
        return stats

    def summarize(docs, repeats):
        rows = [r for d in docs for r in d["rows"] if (r["id"], r["scenario"]) in FOCUS]
        totals = {}
        for arm in RECOVERY_ARMS:
            group = [r for r in rows if r["arm"] == arm]
            check(
                Counter((r["id"], r["scenario"]) for r in group) == {k: repeats for k in FOCUS},
                "Incomplete ticket coverage",
            )
            totals[arm] = counts(group)
            totals[arm]["by_case"] = {k: counts([r for r in group if r["id"] == k]) for k in SUITES}
        return totals

    return dict(formal=summarize(reports[:3], 3), examples=summarize(reports[3:], 1))


def extra_table(totals):
    """Show the original score beside the stricter one. Count missing patches in both denominators."""
    fields = {"verified": "通过原 8 项", "also_passed": "同时通过 12 项"}
    if "preserved" in totals["examples"]["before"]:
        fields["preserved"] = "同时通过 14 项"
    lines = [
        "| 对照 | 原七单中的题目 |" + "".join(f" {label}（前 → 后） |" for label in fields.values()),
        "| --- | --- |" + " ---: |" * len(fields),
    ]
    for name, title in (("formal", "接口关系版"), ("examples", "调用示例版")):
        group = totals[name]
        for case in (*SUITES, None):
            rows = [group[arm]["by_case"][case] if case else group[arm] for arm in RECOVERY_ARMS]
            cells = [" → ".join(f"{r[field]}/{r['tasks']}" for r in rows) for field in fields]
            lines.append(f"| {title} | {case or '合计'} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_mutually_exclusive_group()
    commands.add_argument("--controls", action="store_true", help="Only test original, partial and reference")
    commands.add_argument("--project", type=Path, help="Check an exported local example in offline Docker")
    commands.add_argument(
        "--replay", action="store_true", help="Run extra tests in Docker and compare or save"
    )
    parser.add_argument("--output", type=Path, help="New output file, only for --replay")
    parser.add_argument("--table", action="store_true", help="Show original and additional scores by case")
    parser.add_argument(
        "--preserve",
        action="store_true",
        help="Check two previously passing behaviors after the other 12 checks",
    )
    args = parser.parse_args()
    if args.output and (not args.replay or args.output.exists()):
        parser.error("Choose a new output file with --replay")
    if args.table and (args.project or args.controls):
        parser.error("--table requires the paired results")
    controls = validate(json.loads(BASELINE.read_text(encoding="utf8")))
    if args.project:
        try:
            passed, report = check_project(args.project, controls, preserve=args.preserve)
        except (ValueError, TaskFailure, ServiceError, NotVerified) as exc:
            parser.error(str(exc))
        print(report)
        if not passed:
            raise SystemExit(1)
        return
    if args.controls:
        print(json.dumps(evaluate(controls, {}, preserve=args.preserve), indent=2))
        return
    reports = [
        json.loads(path.read_text(encoding="utf8"))
        for path in (COMPLETION, COMPLETION_STRESS, COMPLETION_FOCUS, COMPLETION_EXAMPLES)
    ]
    compare_completion(*reports[:3], controls)
    compare_examples(reports[3], *reports[:3], controls)
    archive = PRESERVE_ARCHIVE if args.preserve else ARCHIVE
    if args.replay:
        data = evaluate(controls, inputs(reports), preserve=args.preserve)
        if not args.output:
            check(data == json.loads(archive.read_text(encoding="utf8")), "Replay differs from archive")
    else:
        data = json.loads(archive.read_text(encoding="utf8"))
    extra = json.loads(ARCHIVE.read_text(encoding="utf8")) if args.preserve else data
    totals = audit_extra(extra, controls, reports, preserved=data if args.preserve else None)
    print(extra_table(totals) if args.table else json.dumps(totals, indent=2))
    if args.output:
        with args.output.open("x", encoding="utf8") as file:
            print(json.dumps(data, indent=2), file=file)


if __name__ == "__main__":
    main()
