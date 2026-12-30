"""Validate the multi-module oracle in local Docker. No model calls or host imports of generated code."""

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from bench.multifile_cases import CASES, HIDDEN, NAMES, PUBLIC  # noqa: E402
from codepilot.verification import counts, docker_cli, run_suite  # noqa: E402

SOURCE_SHA256 = "92ba175f0ec2bebbbede2b729b146ddb05679beecfe4855f8c0dad9e1e2141d8"
IMPL = ("original", "partial", "reference")
BASELINE = HERE.parents[1] / "docs" / "v5-multifile-controls.json"


def check(value, message):
    if not value:
        raise ValueError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def corpus_hash():
    source = Path(__file__).with_name("multifile_cases.py")
    value = digest(source.read_bytes().replace(b"\r\n", b"\n"))
    check(value == SOURCE_SHA256, "Review and pin the changed synthetic corpus before use")
    return value


def inventory(case):
    return {
        (path, "Checks.test_" + label)
        for path, items in ((PUBLIC, case.public), (HIDDEN, case.hidden))
        for label, _, _ in items
    }


def validate(data):
    check(data["corpus_sha256"] == corpus_hash(), "Fixture version differs")
    check(list(data["cases"]) == [case.id for case in CASES], "Incorrect cases or order")
    for case in CASES:
        versions = data["cases"][case.id]
        for name in IMPL:
            result = versions[name]
            check(
                all(type(n) is int and n >= 0 for n in result.values())
                and result["total"] == 8
                and result["acceptance"] == 5
                and result["acceptance_passed"] <= result["acceptance"]
                and 0 <= result["passed"] - result["acceptance_passed"] <= 3
                and result["skipped"] == 0
                and result["failed"] + result["passed"] == 8,
                f"{case.id}: test inventory",
            )
        original, partial, correct = (versions[v] for v in IMPL)
        check(0 < original["passed"] - original["acceptance_passed"] < 3, f"{case.id}: public red and green")
        check(
            partial["passed"] - partial["acceptance_passed"] == 3
            and partial["failed"] > 0
            and partial["acceptance_passed"] >= original["acceptance_passed"],
            f"{case.id}: partial patch must fail hidden tests only",
        )
        check(correct["passed"] == 8 and correct["acceptance_passed"] == 5, f"{case.id}: reference")
    return data


def controls():
    output = dict(corpus_sha256=corpus_hash(), cases={})
    with tempfile.TemporaryDirectory(prefix="cp-controls-") as tmp:
        root = Path(tmp).resolve()
        cli, output["image"] = docker_cli(root / "config")
        for case in CASES:
            versions = {}
            for version in IMPL:
                tree = case.tree(version, include_hidden=True)
                versions[version] = run_suite(
                    cli, output["image"], root / case.id / version, tree, list(NAMES), ()
                )
            base = versions["original"]
            expected = inventory(case)
            check(
                all(v.keys() == expected and set(v.values()) <= {"pass", "fail"} for v in versions.values()),
                f"{case.id}: enumeration or runtime error",
            )
            for v in versions.values():
                check(
                    all(v[k] == "pass" for k, status in base.items() if status == "pass"),
                    f"{case.id}: regression",
                )
            check(all(v == "pass" for (path, _), v in versions["partial"].items() if path == PUBLIC), case.id)
            output["cases"][case.id] = {k: counts(v).model_dump() for k, v in versions.items()}
            print(case.id, [counts(v).passed for v in versions.values()], flush=True)
    return validate(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    dest = parser.parse_args().output
    check(not dest.exists(), "Output must be new")
    report = controls()
    with dest.open("x", encoding="utf8") as stream:
        print(json.dumps(report, indent=2), file=stream)


if __name__ == "__main__":
    main()
