"""Single supplementary replication, reversing all 32 scheduled attempts without retuning."""

import subprocess
import sys
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import oss_transfer as study  # noqa: E402
from bench import oss_transfer_live as live  # noqa: E402
from bench.oss_suite import digest, require  # noqa: E402

PRIMARY = study.ARCHIVE
ARCHIVE = study.ROOT / "docs/v5-local-checks-reverse.json"
# Locked before the repeat. No one task can be selected or dropped.
TRIALS = "355b7bad7189c6f80cc3c469b001156577d9b5fef9c15919dddf057f675e47d6"
FIRST_COST = {"before": "0.42268296", "after": "0.46385552"}
REMAINING = Decimal(1) - max(map(Decimal, FIRST_COST.values()))
_ORDER = tuple(study.schedule())
_config = study.config


def check_primary(first):
    study.audit(first)
    raw = {k: v for k, v in first.items() if k not in ("summary", "settlement")}
    raw["rows"] = [{k: v for k, v in row.items() if k not in ("score", "outcome")} for row in first["rows"]]
    require(digest(raw) == TRIALS, "Not the registered primary experiment")
    require(first["settlement"]["within_one_fen"], "Reconcile the initial bill before a replication")
    for arm, amount in FIRST_COST.items():
        require(first["summary"]["all"][arm]["cost_cny"] == amount, "Incorrect primary fee")


def _second(controls, *, holiday=False):
    cfg = _config(controls, holiday=holiday)
    cfg["ceiling_each"] = str(REMAINING)
    cfg["primary_trials"] = TRIALS
    cfg["sources"]["oss_reverse.py"] = digest(Path(__file__).read_bytes().replace(b"\r\n", b"\n"))
    return cfg


def _worker(work, label, arm, fingerprint=None):
    command = [
        sys.executable,
        "-I",
        "-B",
        str(Path(__file__).resolve()),
        "_one",
        str(work),
        "--label",
        label,
        "--arm",
        arm,
    ]
    if fingerprint:
        command += ["--confirm", fingerprint]
    subprocess.run(command, check=True, timeout=1600)


@contextmanager
def reverse():
    # Use the original frozen implementation, tests and accounting. The child
    # entry point has to install the same schedule before validating the lock.
    with (
        patch.object(study, "schedule", lambda: reversed(_ORDER)),
        patch.object(study, "config", _second),
        patch.object(study, "ARCHIVE", ARCHIVE),
        patch.object(live, "worker", _worker),
    ):
        yield


def paired(first, second):
    check_primary(first)
    with reverse():
        study.audit(second)
    require(first["controls"] == second["controls"], "Different controls")
    require(first["finished_at"] < second["started_at"], "Overlapping experiments")
    for a, b in zip(first["rows"], reversed(second["rows"]), strict=True):
        require(
            (a["id"], a["arm"], a["calls"][0]["request_sha256"])
            == (b["id"], b["arm"], b["calls"][0]["request_sha256"]),
            "Mismatched input",
        )
    for arm in study.ARMS:
        cost = sum(Decimal(d["summary"]["all"][arm]["cost_cny"]) for d in (first, second))
        require(cost <= 1, "Excess cumulative cost")
    return {
        group: {
            arm: study.total(
                [r for data in (first, second) for r in data["rows"] if r["arm"] == arm and r["id"] in ids]
            )
            for arm in study.ARMS
        }
        for group, ids in {**study.GROUPS, "all": study.TASKS}.items()
    }


def main():
    import json

    action = sys.argv[1] if len(sys.argv) > 1 else "--help"
    if action == "paired":
        print(json.dumps(paired(study.read(PRIMARY), study.read(ARCHIVE)), indent=2))
        return
    if action == "live":
        check_primary(study.read(PRIMARY))
    with reverse():
        if action in ("score", "compare", "replay"):
            study.main()
        else:
            live.main()


if __name__ == "__main__":
    main()
