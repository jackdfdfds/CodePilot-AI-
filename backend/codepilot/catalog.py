"""Server-owned model routes. Clients may select identifiers, never a URL or auth scheme."""

import os
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import OUTPUT_LIMIT
from .keyfile import KeyFile
from .schema import ServiceError


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    env: str
    url: str
    models: tuple[tuple[str, str], ...]
    output_limit: int = OUTPUT_LIMIT

    @property
    def default(self) -> str:
        return self.models[0][0]


DEEPSEEK = Provider(
    "deepseek",
    "DeepSeek",
    "DEEPSEEK_API_KEY",
    "https://api.deepseek.com/chat/completions",
    (("deepseek-flash", "DeepSeek Flash"), ("deepseek-v4-pro", "DeepSeek V4 Pro")),
)
PROVIDERS = (
    DEEPSEEK,
    Provider(
        "openai",
        "OpenAI",
        "OPENAI_API_KEY",
        "https://api.openai.com/v1/chat/completions",
        (("gpt-5.4-mini", "GPT-5.4 mini"), ("gpt-5.4", "GPT-5.4")),
    ),
    Provider(
        "anthropic",
        "Anthropic",
        "ANTHROPIC_API_KEY",
        "https://api.anthropic.com/v1/messages",
        (("claude-sonnet-4-6", "Claude Sonnet 4.6"), ("claude-haiku-4-5-20251001", "Claude Haiku 4.5")),
    ),
    Provider(
        "qwen",
        "通义千问",
        "DASHSCOPE_API_KEY",
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        (("qwen-plus", "Qwen Plus"), ("qwen-flash", "Qwen Flash")),
    ),
    Provider(
        "zhipu",
        "智谱 AI",
        "ZHIPUAI_API_KEY",
        "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        (("glm-4.7", "GLM-4.7"), ("glm-4.7-flash", "GLM-4.7 Flash")),
    ),
    Provider(
        "kimi",
        "Kimi",
        "MOONSHOT_API_KEY",
        "https://api.moonshot.cn/v1/chat/completions",
        (("kimi-k3", "Kimi K3"), ("kimi-k3.1-pro", "Kimi K3.1 Pro")),
        output_limit=16_000,  # Includes reasoning tokens on K3, including on summary requests.
    ),
)
KEY_NAMES = frozenset(p.env for p in PROVIDERS)
BY_ID = {p.id: p for p in PROVIDERS}

Secrets = str | tuple[str, ...] | None


def sensitive(text: str, key: Secrets) -> bool:
    keys = (key,) if isinstance(key, str) else key or ()
    return any(k and k in text for k in keys) or bool(
        re.search(r"(?i)\b(?:sk-[a-z0-9_-]{12,}|bearer\s+\S{10,})", text)
    )


def provider_for(provider: str) -> Provider:
    if provider not in BY_ID:
        raise ServiceError("不支持该模型服务。", 422)
    return BY_ID[provider]


@dataclass(frozen=True)
class Target:
    provider: Provider
    model: str
    key: str = field(repr=False)
    secrets: tuple[str, ...] = field(repr=False)


class Catalog:
    """Only metadata leaves this class via public(). A running task owns an immutable target."""

    def __init__(
        self, database: Path, *, key: str | None = None, offline: bool = False, legacy_deepseek: bool = False
    ):
        self.lock = threading.RLock()
        self.offline = offline
        self._files = {p.id: KeyFile(database, p.id) for p in PROVIDERS}
        self._keys: dict[str, str] = {}
        self._environment: dict[str, str] = {}
        self._sources: dict[str, str] = {}
        self._conflicts: dict[str, str] = {}
        if offline:
            return
        # An injected test key must never implicitly pick up other keys from the host.
        env = os.environ if key is None else {DEEPSEEK.env: key}
        configured = {p.id: env.get(p.env, "").strip() for p in PROVIDERS}
        counts = Counter(configured.values())
        for p in PROVIDERS:
            value = configured[p.id]
            # Do not propagate an existing credential to a newly enabled vendor. Upgrades
            # can keep the original DeepSeek route if it has already returned an answer.
            if value and counts[value] > 1 and not (p == DEEPSEEK and legacy_deepseek):
                self._conflicts[p.id] = value
                value = ""
            if value:
                self._environment[p.id] = self._keys[p.id] = value
                self._sources[p.id] = "environment"
            # A deliberate local override takes precedence. Do not silently fall back to a
            # different account if the saved override cannot be opened.
            if self._files[p.id].available:
                try:
                    value = self._files[p.id].read()
                except OSError:
                    self._keys.pop(p.id, None)
                    self._sources[p.id] = "unreadable"
                else:
                    if value and any(
                        credential == value and other != p.id for other, credential in configured.items()
                    ):
                        self._keys.pop(p.id, None)
                        self._sources[p.id] = "unreadable"
                    elif value:
                        self._keys[p.id] = value
                        self._sources[p.id] = "windows"

    @property
    def secrets(self) -> tuple[str, ...]:
        with self.lock:
            return tuple(
                set(self._keys.values()) | set(self._conflicts.values()) | set(self._environment.values())
            )

    def public(self) -> dict:
        with self.lock:
            return {
                "offline": self.offline,
                "can_remember": KeyFile.available and not self.offline,
                "providers": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "env": p.env,
                        "host": urlsplit(p.url).hostname,
                        "configured": p.id in self._keys,
                        "has_environment": p.id in self._environment,
                        "source": self._sources.get(p.id, "conflict" if p.id in self._conflicts else "none"),
                        "models": [{"id": code, "name": name} for code, name in p.models],
                        "output_limit": p.output_limit,
                    }
                    for p in PROVIDERS
                ],
            }

    def _check_online(self):
        if self.offline:
            raise ServiceError("服务以离线模式启动。请去掉 --offline 后重启。")

    def configure(
        self, provider: str, value: str | None, remember: bool = False, *, override_environment: bool = False
    ):
        p = provider_for(provider)
        with self.lock:
            self._check_online()
            if self._sources.get(p.id) == "environment" and (value is None or not override_environment):
                raise ServiceError(f"无法直接删除 {p.env}，请在模型服务中选择更换密钥。")
            if value is not None:
                value = value.strip()
                if not re.fullmatch(r"[!-~]{8,1024}", value):
                    raise ServiceError("请输入完整的 API Key，不含空格或换行。", 422)
                if value == self._environment.get(p.id):
                    raise ServiceError("该密钥与当前环境变量相同，请填写新密钥。", 422)
                if (
                    value in self._conflicts.values()
                    or value in self._environment.values()
                    or any(k == value and pid != p.id for pid, k in self._keys.items())
                ):
                    raise ServiceError("该密钥已用于其他服务商，请检查选择的服务商。", 422)
            file = self._files[p.id]
            if remember and (not file.available or not value):
                raise ServiceError("当前无法加密保存，请使用临时密钥或环境变量。", 422)
            try:
                if remember:
                    file.write(value)
                elif self._sources.get(p.id) in {"windows", "unreadable"}:
                    file.clear()
            except OSError as exc:
                raise ServiceError("本机密钥存储不可用，请检查文件权限。") from exc
            if value:
                self._keys[p.id] = value
                self._sources[p.id] = "windows" if remember else "session"
            elif p.id in self._environment:
                self._keys[p.id] = self._environment[p.id]
                self._sources[p.id] = "environment"
            else:
                self._keys.pop(p.id, None)
                self._sources.pop(p.id, None)

    def resolve(self, provider: str, model: str | None) -> Target:
        with self.lock:
            self._check_online()
            p = provider_for(provider)
            model = p.default if model is None else model
            if model not in dict(p.models):
                raise ServiceError("所选服务商不支持这个模型，请重新选择。", 422)
            key = self._keys.get(p.id)
            if not key and p.id in self._conflicts:
                raise ServiceError(f"{p.name} 的密钥与其他服务商重复，请单独配置。")
            if not key:
                raise ServiceError(f"请先在模型服务中配置 {p.name} 的 API Key。")
            if not re.fullmatch(r"[!-~]{1,1024}", key):
                raise ServiceError(f"请检查 {p.name} 的 API Key 格式。")
            return Target(p, model, key, self.secrets)
