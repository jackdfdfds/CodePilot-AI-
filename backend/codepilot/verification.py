"""Compare immutable Python snapshots locally. No model or host execution fallback."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .catalog import Secrets, sensitive
from .patch_io import review
from .patches import Patch, is_acceptance, valid_path
from .schema import Run, ServiceError, TestCounts, Verification
from .tools import TaskFailure
from .upstream import DockerEnvironment, DockerEnvironmentConfig
from .workspaces import LocalProject, source_text

IMAGE = "python:3.12-slim"
MAX_BYTES = 8 * 1024 * 1024
MAX_FILES = 500
MAX_RESULTS = 128 * 1024
CHANGED = "验证范围内的文件已变化，请重新比较并验证。"
NO_TESTS = "未找到原有 unittest 测试。请将实现和 test_*.py 或 *_test.py 一起纳入任务范围。"
BAD_RESULTS = "测试未完整执行。请检查 unittest 用例、导入路径和标准库依赖。"
Results = dict[tuple[str, str], str]


class NotVerified(Exception):
    """Only fixed, user-facing messages may cross the process boundary."""


def is_test(path: str) -> bool:
    return Path(path).name.startswith("test_") or path.endswith("_test.py")


def frozen(path: str) -> bool:
    return (
        is_test(path) or is_acceptance(path) or bool({"test", "tests"} & set(path.casefold().split("/")[:-1]))
    )


@dataclass
class Snapshot:
    before: dict[str, bytes]
    after: dict[str, bytes]
    tests: list[str]
    version: str
    frozen_changes: int


def snapshot(run: Run, patch: Patch, root: Path, secrets: Secrets) -> Snapshot:
    if any(f["conflict"] for f in review(run, patch, root, secrets)["files"]):
        raise NotVerified(CHANGED)
    project = LocalProject(root, root.name, secrets, selected=run.selected_files)
    denied = {
        a.file
        for step in run.rounds
        for a in step.actions
        if a.tool == "read_file" and a.status == "rejected"
    }
    paths = sorted(p for p in project.files if p.endswith(".py") and p not in denied)
    if project.limited or len(paths) > MAX_FILES or sum(project.files[p][2] for p in paths) > MAX_BYTES:
        raise NotVerified("验证范围过大，请选择较小的 Python 目录（最多 500 个文件、8 MiB）。")
    original = {}
    digest = hashlib.sha256()
    for path in paths:
        if not valid_path(path, secrets):
            raise NotVerified("验证范围包含不支持的文件路径。")
        raw = project._read(path)
        source_text(raw, secrets)
        original[path] = raw
        digest.update(path.encode() + b"\0" + hashlib.sha256(raw).digest())

    changed = original.copy()
    excluded = 0
    for edit in patch.files:
        if not edit.path.endswith(".py"):
            continue
        if (
            edit.path in denied
            or not valid_path(edit.path, secrets)
            or (
                project.selection
                and not any(
                    edit.path == s or s.endswith("/") and edit.path.startswith(s) for s in project.selection
                )
            )
        ):
            raise NotVerified("补丁超出本次验证范围。")
        if original.get(edit.path) != (edit.before.encode() if edit.before is not None else None):
            raise NotVerified(CHANGED)
        if frozen(edit.path):
            excluded += 1
        elif edit.after is None:
            changed.pop(edit.path)
        else:
            raw = edit.after.encode()
            source_text(raw, secrets)
            changed[edit.path] = raw
    if original == changed:
        raise NotVerified("未发现可验证的 Python 实现变更。测试目录及用例始终使用原版。")
    if len(changed) > MAX_FILES or sum(map(len, changed.values())) > MAX_BYTES:
        raise NotVerified("补丁副本超过 500 个文件或 8 MiB。")
    tests = [path for path in paths if is_test(path)]
    if not tests:
        raise NotVerified(NO_TESTS)
    digest.update(patch.model_dump_json(exclude={"created_dirs"}).encode())
    return Snapshot(original, changed, tests, digest.hexdigest(), excluded)


def stale(run: Run, patch: Patch, root: Path, secrets: Secrets) -> bool:
    result = run.verification
    if not result or not result.snapshot:
        return False
    try:
        return result.snapshot != snapshot(run, patch, root, secrets).version
    except (NotVerified, ServiceError, OSError, TaskFailure, ValueError):
        return True


def docker_cli(config: Path) -> tuple[list[str], str]:
    docker = shutil.which("docker.exe" if os.name == "nt" else "docker")
    if not docker:
        raise NotVerified("未找到 Docker。请先安装并启动本机 Docker。")
    # Use a local endpoint only and an empty CLI config (no injected proxy credentials).
    host = "npipe:////./pipe/dockerDesktopLinuxEngine" if os.name == "nt" else "unix:///var/run/docker.sock"
    if os.name != "nt" and not Path("/var/run/docker.sock").exists():
        host = "unix://" + str(Path.home() / ".docker/run/docker.sock")
    config.mkdir()
    cli = [docker, "--config", str(config), "--host", host]
    options = dict(
        env=DockerEnvironment.cli_env(),
        timeout=6,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        info = (
            subprocess.check_output(
                [*cli, "image", "inspect", "--format", "{{.Os}} {{.Id}}", IMAGE], **options
            )
            .decode()
            .strip()
        )
    except subprocess.CalledProcessError:
        raise NotVerified("请启动本机 Docker Linux 引擎，并先运行 docker pull python:3.12-slim。") from None
    if not re.fullmatch(r"linux sha256:[a-f0-9]{64}", info):
        raise NotVerified("需要本地 Linux 版 python:3.12-slim 镜像。")
    return cli, info.split()[1]


def parse_results(raw: bytes, tests: list[str], secrets: Secrets) -> Results:
    if len(raw) > MAX_RESULTS:
        raise NotVerified("测试报告过大，请缩小验证范围。")
    try:
        records = json.loads(raw)
    except (ValueError, RecursionError):
        raise NotVerified(BAD_RESULTS) from None
    if not isinstance(records, list) or not records:
        raise NotVerified(BAD_RESULTS)
    results = {}
    for record in records:
        if not isinstance(record, list) or len(record) != 3 or not all(isinstance(v, str) for v in record):
            raise NotVerified(BAD_RESULTS)
        path, case, outcome = record
        if (
            path not in tests
            or (path, case) in results
            or sensitive(case, secrets)
            or not re.fullmatch(r"\w{1,96}\.test\w{0,128}", case)
            or outcome not in {"pass", "fail", "skip", "error"}
        ):
            raise NotVerified(BAD_RESULTS)
        results[path, case] = outcome
    if {p for p, _ in results} != set(tests):
        raise NotVerified(BAD_RESULTS)
    return results


def run_suite(
    cli: list[str], image: str, folder: Path, files: dict[str, bytes], tests: list[str], secrets: Secrets
) -> Results:
    work = folder / "work"
    work.mkdir(parents=True)
    shutil.copyfile(Path(__file__).with_name("isolated_unittest.py"), folder / "runner.py")
    (folder / "tests.json").write_text(json.dumps(tests), encoding="utf-8")
    for path, data in files.items():
        dest = work / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    if "," in str(folder) or '"' in str(folder):
        raise NotVerified("Docker 无法挂载当前临时目录，请使用不带逗号或引号的临时路径。")
    # Restrictive umasks on the host must not make the read-only copy inaccessible to UID 65534.
    if os.name != "nt":
        for item in [folder, *folder.rglob("*")]:
            item.chmod(0o755 if item.is_dir() else 0o644)
    docker = DockerEnvironment(cli, folder, DockerEnvironmentConfig(image=image))
    try:
        data = docker.execute()
    except subprocess.CalledProcessError as exc:
        if "run" in exc.cmd:
            raise NotVerified("Docker 无法启动验证容器，请检查引擎及临时目录的共享权限。") from None
        raise NotVerified(BAD_RESULTS) from None
    return parse_results(data, tests, secrets)


def counts(results: Results) -> TestCounts:
    values = list(results.values())
    independent = [v for (path, _), v in results.items() if is_acceptance(path)]
    return TestCounts(
        total=len(values),
        passed=values.count("pass"),
        failed=values.count("fail") + values.count("error"),
        skipped=values.count("skip"),
        acceptance=len(independent),
        acceptance_passed=independent.count("pass"),
    )


def compare(result: Verification, before: Results, after: Results):
    if not before or before.keys() != after.keys():
        raise NotVerified("前后用例清单不一致，无法判断修复效果。")
    result.fixed = sum(v in {"fail", "error"} and after[k] == "pass" for k, v in before.items())
    result.regressions = sum(v == "pass" and after[k] in {"fail", "error"} for k, v in before.items())
    result.failures = [f"{p} · {name}" for (p, name), v in after.items() if v in {"fail", "error"}][:5]
    if result.failures:
        result.status = "failed"
        result.message = "出现新的失败用例。" if result.regressions else "修改后仍有未通过的用例。"
    elif "skip" in before.values() or "skip" in after.values():
        raise NotVerified("存在跳过或预期失败的用例，无法完整验证。")
    else:
        result.status = "passed"
        result.message = "原有失败已修复，未发现回退。" if result.fixed else "前后均通过，未复现原有缺陷。"


def verify(run: Run, patch: Patch, root: Path, secrets: Secrets, publish) -> Verification:
    started = time.monotonic()
    result = Verification()
    run.verification = result
    try:
        sample = snapshot(run, patch, root, secrets)
        result.snapshot = sample.version
        result.frozen_changes = sample.frozen_changes
        with tempfile.TemporaryDirectory(prefix="codepilot-verify-") as tmp:
            base = Path(tmp).resolve()
            cli, result.image = docker_cli(base / "config")
            result.message = "正在测试原始代码"
            publish(result)
            before = run_suite(cli, result.image, base / "before", sample.before, sample.tests, secrets)
            result.before = counts(before)
            result.message = "正在测试补丁副本"
            publish(result)
            after = run_suite(cli, result.image, base / "after", sample.after, sample.tests, secrets)
            result.after = counts(after)
            if stale(run, patch, root, secrets):
                raise NotVerified(CHANGED)
            compare(result, before, after)
    except NotVerified as exc:
        result.status, result.message = "unverified", str(exc)
    except subprocess.TimeoutExpired:
        result.status, result.message = "unverified", "Docker 启动或测试超时，每组测试最多 20 秒。"
    except (OSError, ServiceError, TaskFailure, ValueError, subprocess.SubprocessError):
        result.status, result.message = (
            "unverified",
            "无法准备隔离副本，请检查文件权限、敏感内容及 Docker 环境。",
        )
    result.elapsed_ms = round((time.monotonic() - started) * 1000)
    return result
