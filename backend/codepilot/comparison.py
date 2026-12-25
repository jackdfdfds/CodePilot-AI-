"""Compare input selection on the same two sanitized, prerecorded observations."""

from contextlib import contextmanager
from functools import lru_cache

from .agent import WorkbenchAgent
from .providers import OfflineModel
from .samples import samples
from .schema import Action, ContextPolicy, Run
from .tools import FILES, Practice, tool_result


class Replay:
    """In-memory sink. Do not touch the user's workspace, task history or model credentials."""

    def __init__(self, run: Run, files: dict):
        self.task = run.id
        self.run = run
        self.files = files
        self.project = Practice()
        self.denials = []
        self.store = self

    @contextmanager
    def update(self, _task, _event):
        yield self.run

    def execute(self, action: dict):
        op = Action.model_validate(action)
        op.result = self.files[op.file] if op.file else "\n".join(FILES)
        op.status = "done"
        return {"output": tool_result(op)}

    def get_template_vars(self):
        return {}

    def serialize(self):
        return {}


@lru_cache(maxsize=1)
def compare() -> list[dict]:
    sample = samples()[1]
    files = {a.file: a.result.rstrip("\n") + "\n" for a in sample.rounds[1].actions if a.result}
    rows = []
    for strategy in ("full", "truncate", "compact"):
        policy = ContextPolicy(strategy=strategy, window=1024, threshold=70, keep_ratio=40)
        run = Run(
            mode="demo",
            status="running",
            title="离线对比",
            goal="只读审批练习",
            model="OfflineModel",
            context=policy,
        )
        WorkbenchAgent(OfflineModel(), Replay(run, files), policy).run(run.goal)
        rows.append(
            {
                "policy": policy,
                "requests": len(run.rounds),
                "context": run.rounds[-1].context,
                "summary": next((s.summary for s in run.rounds if s.summary), None),
            }
        )
    return rows
