"""Rebuild frozen, history-free OSS trees and test them in networkless containers."""

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path, PurePosixPath, PureWindowsPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SPEC = json.loads((HERE / "oss_cases.json").read_text("utf8"))
CASES = {case["id"]: case for case in SPEC["cases"]}
FLAGS = [
    "--rm",
    "--pull=never",
    "--network=none",
    "--read-only",
    "--user=65534:65534",
    "--security-opt=no-new-privileges",
    "--cap-drop=ALL",
    "--pids-limit=192",
    "--cpus=1",
    "--memory=512m",
    "--memory-swap=512m",
    "--tmpfs=/work:rw,noexec,nosuid,size=32m,uid=65534,gid=65534,mode=0700",
    "--tmpfs=/tmp:rw,noexec,nosuid,size=128m,mode=1777",
]
ENV = {
    "HOME": "/tmp",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONHASHSEED": "0",
    "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    "PYTHONPATH": "/work:/work/src:/work/tests:/tmp/deps",
    "TZ": "UTC",
    "PY_COLORS": "0",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    if not isinstance(data, bytes):
        data = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def tree_id(tree):
    return digest({name: digest(data) for name, data in tree.items()})


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf8", newline="\n")
    os.replace(tmp, path)


def safe(name):
    path = PurePosixPath(name)
    return (
        name
        and not path.is_absolute()
        and "\\" not in name
        and ":" not in name
        and not re.search(r"[\x00-\x1f<>|?*\"]", name)
        and all(
            p not in ("", ".", "..")
            and p.casefold() != ".git"
            and not p.endswith((" ", "."))
            and not PureWindowsPath(p).is_reserved()
            for p in name.split("/")
        )
    )


def git(source, *args, data=None):
    return subprocess.run(
        ["git", "-C", str(source), *args], input=data, capture_output=True, check=True, timeout=45
    ).stdout


def fetch(work):
    for short, repo in SPEC["repos"].items():
        dest = work / "source" / (short + ".git")
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    "git",
                    "-c",
                    "credential.helper=",
                    "clone",
                    "--bare",
                    "--single-branch",
                    "--no-tags",
                    "https://github.com/" + repo["repo"] + ".git",
                    str(dest),
                ],
                timeout=300,
                check=True,
            )
    wheels = work / "wheels"
    wheels.mkdir(exist_ok=True)
    for name, expected in SPEC["wheels"].items():
        path = wheels / name
        if not path.exists():
            project, version = name.split("-")[:2]
            url = f"https://pypi.org/pypi/{project}/{version}/json"
            with urllib.request.urlopen(url, timeout=45) as response:
                files = json.load(response)["urls"]
            asset = next(a for a in files if a["filename"] == name and a["digests"]["sha256"] == expected)
            require(asset["url"].startswith("https://files.pythonhosted.org/"), "Unexpected wheel mirror")
            with urllib.request.urlopen(asset["url"], timeout=120) as response:
                content = response.read()
            require(digest(content) == expected, "Changed wheel")
            path.write_bytes(content)
        require(digest(path.read_bytes()) == expected, "Wrong local wheel")


def snapshot(source, ref):
    """Read every tracked blob, including files that git archive would omit."""
    entries = {}
    aliases = set()
    for line in git(source, "ls-tree", "-r", "-z", ref).split(b"\0")[:-1]:
        info, raw = line.split(b"\t", 1)
        mode, kind, oid = info.split()
        name = raw.decode("utf8")
        if mode == b"120000" and name in (
            "tests/coerce.py",
            "tests/convert2semver.py",
            "tests/semverwithvprefix.py",
        ):
            aliases.add(name)
        else:
            require(safe(name) and kind == b"blob" and mode in (b"100644", b"100755"), "Unsafe Git path")
        entries[name] = oid
    require(len({p.casefold() for p in entries}) == len(entries) <= 500, "Ambiguous tree")
    stream = io.BytesIO(git(source, "cat-file", "--batch", data=b"\n".join(entries.values()) + b"\n"))
    tree = {}
    for name, oid in entries.items():
        obj, kind, length = stream.readline().split()
        require(obj == oid and kind == b"blob", "Invalid Git blob")
        tree[name] = stream.read(int(length))
        require(stream.read(1) == b"\n", "Incomplete Git blob")
    # The semver fixtures point to examples. Materialize only these exact
    # in-tree Git targets on both platforms, never follow a filesystem link.
    for alias in aliases:
        target = "docs/advanced/" + PurePosixPath(alias).name
        require(tree[alias] == ("../" + target).encode(), "Unexpected link target")
        tree[alias] = tree[target]
    require(sum(map(len, tree.values())) <= 8 * 1024**2, "Snapshot too large")
    return tree


def package(case):
    return SPEC["repos"][case["project"]]["package"]


def allowed(case, base, name):
    return (
        name in base
        and name.startswith(package(case))
        and name.endswith(".py")
        and name != "src/humanize/_version.py"
    )


def fixtures(work, case):
    source = work / "source" / (case["project"] + ".git")
    require(git(source, "rev-parse", case["fix"] + "^").decode().strip() == case["base"], "Not parent")
    base, fix = (snapshot(source, case[rev]) for rev in ("base", "fix"))
    if case["project"] == "humanize":
        # The VCS build hook normally writes this ignored file before the package can be imported.
        for tree in (base, fix):
            tree.setdefault("src/humanize/_version.py", b"__version__ = '0+snapshot'\n")
    tests = {p: v for p, v in fix.items() if p.startswith("tests/") and base.get(p) != v}
    changes = {p: v for p, v in fix.items() if allowed(case, base, p) and base[p] != v}
    require(changes and tests and all(p.endswith(".py") for p in tests), "Missing upstream fix or tests")
    require(not any(p not in fix and p.startswith(("tests/", package(case))) for p in base), "Deleted file")
    return base, tests, changes


# Inputs are trusted snapshots from the pinned Git and PyPI objects or validated
# replacements of existing .py files. No host mounts, checkout, credentials or
# shell commands from the tested repositories are used on the host.
INSTALL = r"""
import pathlib, sys, tarfile, zipfile
with tarfile.open(mode="r|", fileobj=sys.stdin.buffer) as archive:
    for entry in archive:
        if not entry.isfile():
            raise ValueError("Unexpected type")
        root = pathlib.Path("/tmp" if entry.name.startswith("wheels/") else "/work")
        target = root / entry.name
        if not target.resolve().is_relative_to(root):
            raise ValueError("Unexpected file")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.extractfile(entry).read())
for wheel in pathlib.Path("/tmp/wheels").glob("*.whl"):
    with zipfile.ZipFile(wheel) as z:
        z.extractall("/tmp/deps")
    wheel.unlink()
sys.path.insert(0, "/tmp/deps")
catalogs = list(pathlib.Path("/work/src/humanize/locale").glob("*/LC_MESSAGES/humanize.po"))
if catalogs:
    import io
    from babel.messages.mofile import write_mo
    from babel.messages.pofile import read_po
    for po in catalogs:
        with po.open("rb") as source, po.with_suffix(".mo").open("wb") as dest:
            # Ignore unparseable date metadata and use the locale directory
            # for the Arabic catalog whose language header is a display name.
            raw = b"".join(line for line in source if not line.startswith((b'"PO-Revision-Date:', b'"POT-Creation-Date:')))
            if po.parents[1].name == "ar":
                raw = raw.replace('Language: Arabic (عربي)'.encode(), b"Language: ar")
            write_mo(dest, read_po(io.BytesIO(raw)))
"""

PYTEST = [
    "python",
    "-B",
    "-m",
    "pytest",
    "-q",
    "-c",
    "/dev/null",
    "--rootdir=/work",
    "-p",
    "no:cacheprovider",
    "--ignore=tests/test_benchmarks.py",
    "--disable-warnings",
    "--tb=short",
    "--junitxml=/tmp/suite.xml",
    "tests",
]
RUN = (
    INSTALL
    + r"""
import json, subprocess, xml.etree.ElementTree as ET
proc = subprocess.run(sys.argv[1:], capture_output=True, timeout=210)
tests, errors, failed, skipped = [], [], [], []
if pathlib.Path("/tmp/suite.xml").is_file():
    for item in ET.parse("/tmp/suite.xml").iter("testcase"):
        name = item.get("classname","") + "::" + item.get("name","")
        tests.append(name)
        for tag, group in (("failure",failed),("error",errors),("skipped",skipped)):
            if item.find(tag) is not None:
                group.append(name)
print(json.dumps(dict(rc=proc.returncode, tests=tests, errors=errors, failed=failed, skipped=skipped,
                      debug=(proc.stdout+proc.stderr)[-4000:].decode("utf8","replace") if proc.returncode else "")))
"""
)


@lru_cache(maxsize=2)
def dependencies(work, catalogs):
    out = {}
    for name, expected in SPEC["wheels"].items():
        if not catalogs and name.startswith("babel-"):
            continue
        raw = (work / "wheels" / name).read_bytes()
        require(digest(raw) == expected, "Dependency hash mismatch")
        out["wheels/" + name] = raw
    return out


def payload(work, tree):
    buf = io.BytesIO()
    wheels = dependencies(work, "src/humanize/__init__.py" in tree)
    with tarfile.open(mode="w", fileobj=buf) as archive:
        for name, raw in (tree | wheels).items():
            require(safe(name), "Unsafe file")
            entry = tarfile.TarInfo(name)
            entry.size = len(raw)
            archive.addfile(entry, io.BytesIO(raw))
    return buf.getvalue()


def grade(work, tree, *, debug=None):
    args = ["docker", "run", "-i", *FLAGS, "-w", "/work"]
    for key, value in ENV.items():
        args.extend(["-e", key + "=" + value])
    proc = subprocess.run(
        [*args, SPEC["image"], "python", "-I", "-B", "-c", RUN, *PYTEST],
        input=payload(work, tree),
        capture_output=True,
        timeout=250,
    )
    if proc.returncode:
        raise RuntimeError(
            "Container failed " + str(proc.returncode) + " " + proc.stderr[-600:].decode(errors="replace")
        )
    report = json.loads(proc.stdout)
    if debug and report["debug"]:
        debug.write_text(report["debug"], encoding="utf8")
    tests, failed, errors, skipped = (sorted(report[k]) for k in ("tests", "failed", "errors", "skipped"))
    return dict(
        rc=report["rc"],
        total=len(tests),
        failed=len(failed),
        errors=len(errors),
        skipped=len(skipped),
        suite=digest(tests),
        skip_id=digest(skipped),
        failures=failed[:25],
        error_ids=errors[:10],
    )


def passed(result, reference):
    return (
        result["rc"] == 0
        and result["total"] > result["skipped"]
        and not result["failed"]
        and not result["errors"]
        and result == reference
    )


def control(work, case):
    base, tests, changes = fixtures(work, case)
    result = dict(
        id=case["id"],
        files=len(base),
        snapshot=tree_id(base),
        hidden=tree_id(tests),
        tests=sorted(tests),
        official=tree_id(changes),
        changed=sorted(changes),
    )
    for key, tree in (("public", base), ("before", base | tests), ("fixed", base | tests | changes)):
        score = grade(work, tree, debug=work / (case["id"] + "-" + key + ".log"))
        result[key] = score
        print(
            case["id"],
            key,
            score["rc"],
            score["total"],
            score["failed"],
            score["errors"],
            score["skipped"],
            flush=True,
        )
    a, b, c = (result[k] for k in ("public", "before", "fixed"))
    require(passed(a, a) and passed(c, c), "Non-green control " + case["id"])
    require(
        b["rc"] == 1
        and b["failed"]
        and not b["errors"]
        and b["suite"] == c["suite"]
        and b["skip_id"] == c["skip_id"]
        and b["total"] > a["total"],
        "Non-red control " + case["id"],
    )
    write_json(work / (case["id"] + "-control.json"), result)
    return result


def controls(work, jobs, only):
    require(1 <= jobs <= 4, "Choose 1-4 jobs")
    with ThreadPoolExecutor(jobs) as pool:
        futures = [
            pool.submit(control, work, case) for case in CASES.values() if not only or case["id"] in only
        ]
        results = [f.result() for f in futures]
    if not only:
        write_json(work / "controls.json", {r["id"]: r for r in results})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["fetch", "controls"])
    cli.add_argument("work", type=Path)
    cli.add_argument("--jobs", type=int, default=2)
    cli.add_argument("--only", nargs="+", choices=list(CASES))
    args = cli.parse_args()
    if args.action == "fetch":
        fetch(args.work.resolve())
    else:
        controls(args.work.resolve(), args.jobs, args.only)
