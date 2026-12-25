"""Bridge the pinned mini-SWE-agent loop to an event log and asynchronous web approvals."""

import json
import logging
import threading
from contextlib import suppress

import httpx

from .context import ObservedContext, selector_config
from .providers import (
    MODEL_NAME,
    SYSTEM,
    BaseModelAdapter,
    DeepSeekModel,
    sensitive,
)
from .schema import Action, ContextPolicy, CreateRequest, Run, ServiceError, Usage
from .store import Stopped, Store, interrupt
from .tools import TaskFailure, tool_result
from .upstream import DefaultAgent, Submitted
from .workspaces import LocalProject


class ReviewEnvironment:
    def __init__(self, store: Store, task: str, project: LocalProject, *, allow_selected: bool = False):
        self.store = store
        self.task = task
        self.project = project
        self.allow_selected = allow_selected
        self.denials: list[str] = []
        self.blocked: set[tuple] = set()

    def execute(self, action: dict) -> dict:
        action_id = action["id"]
        key = (action["tool"], action.get("file"), (action.get("query") or "").casefold())
        if key in self.blocked:
            with self.store.update(self.task, "action.blocked", action_id) as task:
                op = next(a for a in task.rounds[-1].actions if a.id == action_id)
                op.status = "rejected"
                op.feedback = "此前已拒绝，后端已拦截重复请求。"
            return {"output": tool_result(op)}
        event = "action.approved_from_scope" if self.allow_selected else "action.waiting"
        with self.store.update(self.task, event, action_id) as task:
            op = next(a for a in task.rounds[-1].actions if a.id == action_id)
            if self.allow_selected:
                if not task.selected_files or set(task.selected_files) != set(self.project.files):
                    raise TaskFailure("授权范围发生变化，已停止读取。")
                op.status = "approved"
                op.scoped = True
            else:
                op.status = "waiting"
                task.status = "waiting"
        if not self.allow_selected:
            self.store.wait_for_decision(self.task)
        with self.store.changed:
            task = self.store.get(self.task)
            op = next(a for a in task.rounds[-1].actions if a.id == action_id)
            if op.status == "rejected":
                self.blocked.add(key)
                if op.tool == "read_file":
                    self.project.exclude(op.file)
                self.denials.append(json.dumps([op.command, op.feedback], ensure_ascii=False))
                return {"output": tool_result(op)}
            if task.status != "running" or op.status != "approved":
                raise Stopped
        # Do not block cancellation or SQLite readers during a local search.
        result = self.project.observe(op)
        warning = op.warning
        with self.store.update(self.task, "action.executed", action_id) as task:
            op = next(a for a in task.rounds[-1].actions if a.id == action_id)
            op.result = result
            op.warning = warning
            op.status = "done"
            op.returncode = 0
        return {"output": tool_result(op)}

    def get_template_vars(self) -> dict:
        return {}

    def serialize(self) -> dict:
        return {}


class WorkbenchAgent(DefaultAgent):
    def __init__(self, model: BaseModelAdapter, env: ReviewEnvironment, policy: ContextPolicy):
        model.context_window = policy.window
        super().__init__(
            model,
            env,
            system_template=SYSTEM,
            instance_template="{{task}}",
            step_limit=model.max_calls,
            cost_limit=0,
            context=selector_config(policy),
        )
        self.context = ObservedContext(self.context, policy)

    def execute_actions(self, message: dict) -> list[dict]:
        plans = [Action.model_validate(a) for a in message["extra"]["actions"]]
        partial = bool(message["extra"].get("partial"))
        event = "model.responded" if plans else ("run.incomplete" if partial else "run.completed")
        with self.env.store.update(self.env.task, event) as run:
            step = run.rounds[-1]
            step.actions = plans
            usage = message["extra"]["usage"]
            step.usage = Usage.model_validate(usage) if usage else None
            if not plans:
                step.title = "生成分析结果"
                run.answer = message["content"]
                run.status = "incomplete" if partial else "completed"
                run.exit_status = "Length" if partial else "Answered"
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
    def __init__(self, store: Store, key: str, transport: httpx.BaseTransport | None = None):
        self.store = store
        self.key = key
        self.transport = transport

    def start(self, req: CreateRequest) -> Run:
        self.check_text(req.goal)
        if not self.key:
            raise ServiceError("请在后端设置 DEEPSEEK_API_KEY 并重启服务。", 409)
        if not req.consent:
            raise ServiceError("请先确认发送范围和模型费用。", 422)
        if req.allow_selected and not req.selected_files:
            raise ServiceError("批量授权仅限本次明确选择的文件。", 422)
        if req.context.strategy == "truncate" and req.context.keep_ratio >= req.context.threshold:
            raise ServiceError("截断后的保留比例需要低于触发阈值。", 422)
        workspace, root = self.store.workspace(req.workspace_id)
        project = LocalProject(root, workspace.name, self.key, selected=req.selected_files)
        prompt = self.build_prompt(req)
        run, created = self.store.create(req, MODEL_NAME, project.name)
        if created:
            threading.Thread(
                target=self._drive, args=(run, project, prompt), name=f"run-{run.id[:8]}", daemon=True
            ).start()
        return run

    def build_prompt(self, req: CreateRequest) -> str:
        parts = []
        if req.parent_id:
            parent = self.store.get(req.parent_id)
            if (
                parent.workspace_id != req.workspace_id
                or parent.status not in {"completed", "incomplete"}
                or not parent.answer
            ):
                raise ServiceError("只能继续当前项目中已有回答的对话。", 422)
            # Only the prior exchange is shared. Tool output and approvals never roll over.
            last = {"question": parent.goal, "answer": parent.answer[-8000:]}
            parts.append("上一轮问答（仅作参考）\n" + json.dumps(last, ensure_ascii=False))
        if req.allow_selected:
            parts.append("本次授权文件\n" + json.dumps(req.selected_files, ensure_ascii=False))
        parts.append(req.goal.strip() if not parts else "当前问题\n" + req.goal.strip())
        return "\n\n".join(parts)

    def check_text(self, value: str):
        if not value.strip() or sensitive(value, self.key):
            raise ServiceError("请填写有效文本，不要输入密钥或访问凭证。", 422)

    def _drive(self, run: Run, project: LocalProject, prompt: str) -> None:
        try:
            model = DeepSeekModel(self.key, self.transport, project=project, max_calls=run.max_calls)
            env = ReviewEnvironment(self.store, run.id, project, allow_selected=run.allow_selected)
            agent = WorkbenchAgent(model, env, run.context or ContextPolicy())
            result = agent.run(prompt)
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
                elif step.kind == "summary" and not step.summary:
                    step.title = "生成摘要失败"
                step.warning = reason
