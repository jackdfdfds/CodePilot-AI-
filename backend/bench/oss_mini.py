"""Isolated entrypoint. Run with the *upstream* mini-SWE-agent interpreter."""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

# -I keeps the user's site, CodePilot, and the vendored core off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from oss_suite import ENV, FLAGS, HERE, INSTALL, SPEC, require  # noqa: E402

# This code runs inside the disposable container, never against a host checkout.
COLLECT = r"""
import base64, hashlib, json, pathlib, sys
expected = json.load(sys.stdin)
out = {}
for path in pathlib.Path(".").rglob("*"):
    key = path.as_posix()
    if any(part in (".pytest_cache", "__pycache__") for part in path.parts):
        continue
    if key not in expected and (key.endswith(".mo") and key.startswith("src/humanize/locale/")):
        continue
    if path.is_symlink() or (not path.is_dir() and not path.is_file()):
        out[key] = None
    elif path.is_file():
        if key not in expected or path.stat().st_size > 524288:
            out[key] = None
        else:
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != expected[key]:
                out[key] = base64.b64encode(data).decode()
    expected.pop(key, None)
out.update({name: None for name in expected})
print(json.dumps(out))
"""


def docker(cid, script, data):
    proc = subprocess.run(
        ["docker", "exec", "-i", "-w", "/work", cid, "python", "-I", "-B", "-c", script],
        input=data,
        capture_output=True,
        timeout=75,
    )
    require(proc.returncode == 0, "Container preparation or collection failed")
    return proc.stdout


def run(job):
    import minisweagent
    import yaml
    from minisweagent.agents.interactive import InteractiveAgent
    from minisweagent.environments.docker import DockerEnvironment
    from minisweagent.models.litellm_model import LitellmModel

    package = Path(minisweagent.__file__).resolve().parent
    expected = Path(job["checkout"]).resolve() / "src" / "minisweagent"
    require(package == expected and not package.is_relative_to(HERE.parent), "Wrong agent distribution")
    template = (package / "config/mini.yaml").read_bytes()
    cfg = yaml.safe_load(template)
    cfg["model"]["model_kwargs"].update(
        api_base=f"http://127.0.0.1:{int(job['port'])}/v1",
        api_key=job["token"],
        temperature=0,
        max_tokens=3072,
        num_retries=0,
        timeout=140,
    )
    model = LitellmModel(
        model_name="openai/deepseek-flash",
        context_window=1_000_000,
        cost_tracking="ignore_errors",
        **cfg["model"],
    )
    cfg["agent"].update(mode="yolo", confirm_exit=False, step_limit=8, cost_limit=0)
    env = DockerEnvironment(
        image=SPEC["image"],
        cwd="/work",
        run_args=FLAGS,
        container_timeout="20m",
        env=cfg["environment"]["env"] | ENV,
        forward_env=[],
    )
    cid = env.container_id
    require(re.fullmatch("[a-f0-9]{64}", cid), "Wrong container ID")
    try:
        docker(cid, INSTALL, sys.stdin.buffer.read())
        agent = InteractiveAgent(model, env, **cfg["agent"])
        status = agent.run(task=job["goal"])["exit_status"]
        edits = json.loads(docker(cid, COLLECT, json.dumps(job["hashes"]).encode()))
        return dict(
            exit=status, steps=agent.n_calls, changes=edits, template=hashlib.sha256(template).hexdigest()
        )
    finally:
        # The upstream destructor uses POSIX shell syntax. Stop only this
        # disposable container synchronously on Windows as well.
        env.container_id = None
        subprocess.run(["docker", "stop", "--time=1", cid], capture_output=True, check=True, timeout=30)


if __name__ == "__main__":
    target = Path(sys.argv[1])
    try:
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import DummyInput
        from prompt_toolkit.output import DummyOutput

        # No Windows console is attached to this unattended process.
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            result = run(json.loads(sys.stdin.buffer.readline()))
    except Exception as error:
        # Never store LiteLLM exceptions, command output, API data or model text.
        frames = []
        tb = error.__traceback__
        while tb:
            frames.append([Path(tb.tb_frame.f_code.co_filename).name, tb.tb_lineno])
            tb = tb.tb_next
        result = {"error": type(error).__name__, "frames": frames[-7:]}
    target.write_text(json.dumps(result), encoding="utf8")
