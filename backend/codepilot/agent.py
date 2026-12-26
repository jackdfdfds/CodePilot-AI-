"""Bridge the pinned mini-SWE-agent loop to an event log and asynchronous web approvals."""

import json
import logging
import threading
from contextlib import suppress

import httpx

from .catalog import Catalog, Target, sensitive
from .context import ObservedContext, selector_config
from .patches import EditProject
from .providers import EDIT_SYSTEM, SYSTEM, BaseModelAdapter, ProviderModel
from .schema import Action, ContextPolicy, CreateRequest, Run, ServiceError, Usage
from .store import Stopped, Store, interrupt
from .streaming import StreamInterrupted
from .tools import TaskFailure, tool_result
from .upstream import DefaultAgent, Submitted
from .workspaces import LocalProject


class ReviewEnvironment:
    def __init__(self, store: Store, task: str, project: LocalProject, *, automatic: bool = False):
        self.store = store
        self.task = task
        self.project = project
        self.automatic = automatic
        self.denials: list[str] = []
        self.blocked: set[tuple] = set()

    def execute(self, action: dict) -> dict:
        action_id = action["id"]
        if action["status"] == "failed":
            return {"output": tool_result(Action.model_validate(action))}
        key = (action["tool"], action.get("file"), (action.get("query") or "").casefold())
        if key in self.blocked:
            with self.store.update(self.task, "action.blocked", action_id) as task:
                op = next(a for a in task.rounds[-1].actions if a.id == action_id)
                op.status = "rejected"
                op.feedback = "此前已拒绝，后端已拦截重复请求。"
            return {"output": tool_result(op)}
        event = "action.approved_from_scope" if self.automatic else "action.waiting"
        with self.store.update(self.task, event, action_id) as task:
            op = next(a for a in task.rounds[-1].actions if a.id == action_id)
            if self.automatic:
                if tuple(task.selected_files) != self.project.selection:
                    raise TaskFailure("授权范围发生变化，已停止读取。")
                if not (
                    task.read_grant_id or task.allow_project or (task.allow_selected and task.selected_files)
                ):
                    raise TaskFailure("没有本次提问的读取授权，已停止读取。")
                op.status = "approved"
                op.scoped = True
            else:
                op.status = "waiting"
                task.status = "waiting"
        if not self.automatic:
            self.store.wait_for_decision(self.task)
        with self.store.changed:
            task = self.store.worker_run(self.task)
            op = next(a for a in task.rounds[-1].actions if a.id == action_id)
            if op.status == "rejected":
                self.blocked.add(key)
                if op.tool == "read_file":
                    self.project.exclude(op.file)
                self.denials.append(json.dumps([op.command, op.feedback], ensure_ascii=False))
                return {"output": tool_result(op)}
            if task.status != "running" or op.status != "approved":
                raise Stopped
            if task.read_grant_id == action_id:
                self.automatic = True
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
            system_template=EDIT_SYSTEM if env.project.editing else SYSTEM,
            instance_template="{{task}}",
            step_limit=model.max_calls,
            cost_limit=0,
            context=selector_config(policy),
        )
        self.context = ObservedContext(self.context, policy)

    def execute_actions(self, message: dict) -> list[dict]:
        plans = [Action.model_validate(a) for a in message["extra"]["actions"]]
        partial = bool(message["extra"].get("partial"))
        project = self.env.project
        patch = project.patch if isinstance(project, EditProject) else None
        event = "model.responded" if plans else ("run.incomplete" if partial else "run.completed")
        with self.env.store.update(self.env.task, "patch.proposed" if patch else event, patch=patch) as run:
            step = run.rounds[-1]
            step.actions = plans
            usage = message["extra"]["usage"]
            step.usage = Usage.model_validate(usage) if usage else None
            if patch:
                step.title = "生成待审查的修改"
                run.patch = patch.info()
                run.answer = project.summary
                run.status = "completed"
                run.exit_status = "Proposed"
            elif not plans:
                step.title = "生成分析结果"
                run.answer = message["content"]
                run.status = "incomplete" if partial else "completed"
                run.exit_status = "Length" if partial else "Answered"
            elif len(plans) == 1:
                step.title = plans[0].label
            else:
                step.title = f"检查项目文件 · {len(plans)} 个动作"
        if not plans or patch:
            raise Submitted({"role": "exit", "content": "", "extra": {"exit_status": "Answered"}})
        return super().execute_actions(message)

    def handle_uncaught_exception(self, e: Exception) -> list[dict]:
        # The service maps exceptions to safe public messages. Do not store tracebacks in model context.
        return []


class Runner:
    def __init__(self, store: Store, catalog: Catalog, transport: httpx.BaseTransport | None = None):
        self.store = store
        self.catalog = catalog
        self.transport = transport

    def start(self, req: CreateRequest) -> Run:
        # Serialize selection and registration with credential changes, never with network requests.
        with self.catalog.lock:
            return self._start(req)

    def _start(self, req: CreateRequest) -> Run:
        self.check_text(req.goal)
        self.check_text(req.request_id)
        if req.mode == "deepseek" and req.provider != "deepseek":
            raise ServiceError("模型服务与任务类型不一致。", 422)
        target = self.catalog.resolve(req.provider, req.model)
        if not req.consent:
            raise ServiceError("请先确认发送范围和模型费用。", 422)
        if req.allow_project and (req.allow_selected or req.selected_files):
            raise ServiceError("选定范围后仅允许读取已选文件或目录。", 422)
        if req.allow_selected and not req.selected_files:
            raise ServiceError("请先选取要读取的文件或目录。", 422)
        if req.context.strategy == "truncate" and req.context.keep_ratio >= req.context.threshold:
            raise ServiceError("截断后的保留比例需要低于触发阈值。", 422)
        workspace, root = self.store.workspace(req.workspace_id)
        if req.intent == "edit" and workspace.kind != "local":
            raise ServiceError("公开仓库快照仅供阅读。请打开本机项目后再生成修改。", 422)
        project_type = EditProject if req.intent == "edit" else LocalProject
        project = project_type(root, workspace.name, target.secrets, selected=req.selected_files)
        project.prioritize(req.goal)
        prompt = self.build_prompt(req)
        run, created = self.store.create(req, target.model, project.name)
        if created:
            threading.Thread(
                target=self._drive, args=(run, project, prompt, target), name=f"run-{run.id[:8]}", daemon=True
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
            if parent.provider != req.provider and not req.share_history:
                raise ServiceError("切换模型服务商后，请确认是否发送上一轮问答。", 422)
            self.check_text(parent.goal)
            self.check_text(parent.answer[-8000:])
            # Only the prior exchange is shared. Tool output and approvals never roll over.
            last = {"question": parent.goal, "answer": parent.answer[-8000:]}
            parts.append("上一轮问答（仅作参考）\n" + json.dumps(last, ensure_ascii=False))
        if req.allow_selected:
            label = (
                "本次授权文件和目录（以 / 结尾的是目录）"
                if any(p.endswith("/") for p in req.selected_files)
                else "本次授权文件"
            )
            parts.append(label + "\n" + json.dumps(req.selected_files, ensure_ascii=False))
        elif req.selected_files:
            parts.append("用户已选择部分文件或目录。请先通过 list_files() 查看可用路径，再在所选范围内分析。")
        parts.append(req.goal.strip() if not parts else "当前问题\n" + req.goal.strip())
        return "\n\n".join(parts)

    def check_text(self, value: str):
        if not value.strip() or sensitive(value, self.catalog.secrets):
            raise ServiceError("请填写有效文本，不要输入密钥或访问凭证。", 422)

    def _drive(self, run: Run, project: LocalProject, prompt: str, target: Target) -> None:
        try:
            model = ProviderModel(
                target,
                self.transport,
                project=project,
                max_calls=run.max_calls,
                publish=lambda delta: self.store.stream(run.id, delta),
            )
            env = ReviewEnvironment(
                self.store, run.id, project, automatic=run.allow_selected or run.allow_project
            )
            agent = WorkbenchAgent(model, env, run.context or ContextPolicy())
            result = agent.run(prompt)
            if result.get("exit_status") != "Answered":
                raise TaskFailure("已达到调用上限，停止本次任务。")
            return
        except Stopped:
            return
        except StreamInterrupted as exc:
            if self.store.keep_interrupted_answer(run.id):
                return
            reason = str(exc)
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
