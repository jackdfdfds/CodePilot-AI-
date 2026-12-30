"""CodePilot adaptation of mini-SWE-agent's DockerEnvironment (eea7bc9, MIT).

A fixed unittest entry point replaces shell actions. The caller supplies a fresh
read-only staging directory, never the live project or a model command.
"""

import os
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DockerEnvironmentConfig:
    image: str
    cwd: str = "/check/work"
    timeout: int = 20
    pull_timeout: int = 15
    container_timeout: str = "50"
    run_args: tuple[str, ...] = (
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "--pids-limit=64",
        "--cpus=1",
        "--memory=256m",
        "--memory-swap=256m",
        "--log-driver=none",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777",
        "--ulimit=nofile=256:256",
        "--ulimit=fsize=1048576:1048576",
    )


class DockerEnvironment:
    @staticmethod
    def cli_env() -> dict[str, str]:
        # The daemon and empty CLI config are selected explicitly. No context,
        # proxy variables, model credentials or user-controlled Docker options.
        keys = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "TEMP",
            "TMP",
            "TMPDIR",
            "HOME",
            "USERPROFILE",
            "LANG",
            "LC_ALL",
        }
        return {k: v for k, v in os.environ.items() if k.upper() in keys}

    def __init__(self, cli: list[str], folder: Path, config: DockerEnvironmentConfig):
        self.cli = cli
        self.config = config
        self.folder = folder
        self.container_id = f"codepilot-{uuid.uuid4().hex}"

    def _call(self, *cmd: str, timeout: int, capture: bool = False) -> bytes:
        result = subprocess.run(
            [*self.cli, *cmd],
            env=self.cli_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=timeout,
            check=True,
        )
        return result.stdout or b""

    def _start_container(self):
        self._call(
            "run",
            "-d",
            "--name",
            self.container_id,
            "-w",
            self.config.cwd,
            *self.config.run_args,
            "--mount",
            f"type=bind,source={self.folder},target=/check,readonly",
            "--entrypoint=/bin/sleep",
            self.config.image,
            self.config.container_timeout,
            timeout=self.config.pull_timeout,
        )

    def execute(self) -> bytes:
        # A fresh container per side prevents state left by the baseline influencing the candidate.
        try:
            self._start_container()
            self._call(
                "exec",
                self.container_id,
                "/usr/local/bin/python",
                "-I",
                "-B",
                "/check/runner.py",
                timeout=self.config.timeout,
            )
            # Never capture unbounded test stdout, traceback text or a complete user-controlled file.
            return self._call(
                "exec",
                self.container_id,
                "/usr/bin/head",
                "-c",
                "131073",
                "/tmp/result.json",
                timeout=4,
                capture=True,
            )
        finally:
            self.cleanup()

    def cleanup(self):
        # --rm and the short-lived PID 1 also cover interrupted clients.
        try:
            self._call("rm", "-f", self.container_id, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
