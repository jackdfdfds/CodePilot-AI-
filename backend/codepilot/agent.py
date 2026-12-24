"""Bridge the pinned mini-SWE-agent loop to an event log and asynchronous web approvals."""

import logging
import os
import sys
import threading
from contextlib import suppress

import httpx

from . import MAX_CALLS, ROOT
from .providers import MODEL_NAME, SYSTEM, BaseModelAdapter, DeepSeekModel, OfflineModel, sensitive
from .schema import Action, CreateRequest, Round, Run, ServiceError, Usage
from .store import Stopped, Store, interrupt
from .tools import Practice, TaskFailure, tool_result

# The vendor package reads a global .env on import. Isolate it from the upstream CLI's settings.
os.environ["MSWEA_GLOBAL_CONFIG_DIR"] = str(ROOT / ".state" / "vendor-config")
os.environ["MSWEA_SILENT_STARTUP"] = "1"
sys.path.insert(0, str(ROOT / "backend" / "vendor"))
from minisweagent.agents.default import DefaultAgent  # noqa: E402
from minisweagent.exceptions import Submitted  # noqa: E402


class ReviewEnvironment:
    def __init__(self, store: Store, task: str, project: Practice):
        self.store = store
        self.task = task
        self.project = project

    def execute(self, action: dict) -> dict:
        action_id = action["id"]
        with self.store.update(self.task, "action.waiting", action_id) as task:
            op = next(a for a in task.rounds[-1].actions if a.id == action_id)
            op.status = "waiting"
            task.status = "waiting"

        self.store.wait_for_decision(self.task)
        with self.store.changed:
            task = self.store.get(self.task)
            op = next(a for a in task.rounds[-1].actions if a.id == action_id)
            if op.status == "rejected":
                return {"output": tool_result(op)}
            if task.status != "running" or op.status != "approved":
                raise Stopped
            # Serialise these bounded local reads with cancellation. Never hold this lock during inference.
            with self.store.update(self.task, "action.executed", action_id) as task:
                op = next(a for a in task.rounds[-1].actions if a.id == action_id)
                op.result = self.project.observe(op)
                op.status = "done"
                op.returncode = 0
            return {"output": tool_result(op)}

    def get_template_vars(self) -> dict:
        return {}

    def serialize(self) -> dict:
        return {}


class WorkbenchAgent(DefaultAgent):
    def __init__(self, model: BaseModelAdapter, env: ReviewEnvironment):
        super().__init__(
            model,
            env,
            system_template=SYSTEM,
            instance_template="{{task}}",
            step_limit=MAX_CALLS,
            cost_limit=0,
            context={"context_class": "full"},
        )

    def query(self) -> dict:
        if self.n_calls < MAX_CALLS:
            with self.env.store.update(self.env.task, "model.requested") as run:
                run.rounds.append(Round(number=self.n_calls + 1, title="等待模型回复"))
        return super().query()

    def execute_actions(self, message: dict) -> list[dict]:
        plans = [Action.model_validate(a) for a in message["extra"]["actions"]]
        event = "model.responded" if plans else "run.completed"
        with self.env.store.update(self.env.task, event) as run:
            step = run.rounds[-1]
            step.actions = plans
            usage = message["extra"]["usage"]
            step.usage = Usage.model_validate(usage) if usage else None
            if not plans:
                step.title = "生成分析结果"
                run.answer = message["content"]
                run.status = "completed"
                run.exit_status = "Answered"
            elif len(plans) == 1:
                step.title = plans[0].label
            else:
                step.title = f"检查项目文件 · {len(plans)} 个动作"
        if not plans:
            raise Submitted({"role": "exit", "content": "", "extra": {"exit_status": "Answered"}})
        return super().execute_actions(message)

    def handle_uncaught_exception(self, e: Exception) -> list[dict]:
        # The service maps exceptions to safe public messages. Do not store tracebacks in model context.
        return []


class Runner:
    def __init__(
        self, store: Store, key: str, project: Practice, transport: httpx.BaseTransport | None = None
    ):
        self.store = store
        self.key = key
        self.project = project
        self.transport = transport

    def start(self, req: CreateRequest) -> Run:
        self.check_text(req.goal)
        if req.mode == "deepseek":
            if not self.key:
                raise ServiceError("请在后端设置 DEEPSEEK_API_KEY 并重启服务。", 409)
            if not req.consent:
                raise ServiceError("请先确认发送范围和模型费用。", 422)
        run, created = self.store.create(req, MODEL_NAME if req.mode == "deepseek" else "OfflineModel")
        if created:
            threading.Thread(target=self._drive, args=(run,), name=f"run-{run.id[:8]}", daemon=True).start()
        return run

    def check_text(self, value: str):
        if not value.strip() or sensitive(value, self.key):
            raise ServiceError("请填写有效文本，不要输入密钥或访问凭证。", 422)

    def _drive(self, run: Run) -> None:
        try:
            model = DeepSeekModel(self.key, self.transport) if run.mode == "deepseek" else OfflineModel()
            agent = WorkbenchAgent(model, ReviewEnvironment(self.store, run.id, self.project))
            result = agent.run(run.goal)
            if result.get("exit_status") != "Answered":
                raise TaskFailure("已达到调用上限，停止本次任务。")
            return
        except Stopped:
            return
        except TaskFailure as exc:
            reason = str(exc)
        except Exception as exc:
            logging.error("Run %s: %s", run.id, type(exc).__name__)
            reason = "任务意外中断，已停止后续动作。"
        with suppress(Stopped), self.store.update(run.id, "run.failed") as task:
            interrupt(task, failure=reason)
            if task.rounds:
                step = task.rounds[-1]
                if step.title == "等待模型回复":
                    step.title = "模型调用失败"
                step.warning = reason
