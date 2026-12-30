"""Decode provider SSE into public text deltas and one complete, verifiable model turn."""

import json
import re
from collections.abc import Callable, Iterator

import httpx

from .catalog import Target, sensitive
from .tools import LOOKUP_LIMIT, TaskFailure

# Only public text is sent. An empty string checks for cancellation, None withdraws
# an introductory sentence if the model subsequently decides to use a tool.
Publish = Callable[[str | None], None]


class StreamInterrupted(TaskFailure):
    def __init__(self):
        super().__init__("模型的回复流中断了，请稍后重试。")


def _events(response: httpx.Response) -> Iterator[dict]:
    data = []
    for line in response.iter_lines():
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            raw = "\n".join(data).strip()
            data.clear()
            if raw == "[DONE]":
                return
            if not raw:
                continue
            event = json.loads(raw)
            if event.get("error") or event.get("type") == "error":
                raise TaskFailure("模型服务中断了本次回复，请稍后重试。")
            yield event


# A credential can straddle any number of SSE events. Hold only ambiguous suffixes,
# so the first ordinary character does not wait behind a fixed-size lookbehind.
_POSSIBLE_KEY = re.compile(r"(?i)\b(?:s|sk|sk-[a-z0-9_-]*|b|be|bea|bear|beare|bearer(?:\s+\S*)?)\Z")


class _Preview:
    def __init__(self, target: Target, publish: Publish | None):
        self.keys = tuple(key for key in target.secrets if key)
        self.publish = publish
        self.pending = ""
        self.previous = ""
        self.tools = False

    def push(self, text: str = "", *, tool: bool = False):
        if not self.publish:
            return
        if tool and not self.tools:
            self.tools = True
            self.publish(None)
            return
        if not text or self.tools:
            self.publish("")
            return
        buf = self.pending + text
        if sensitive(self.previous + buf, self.keys):
            raise TaskFailure("模型没有提供可安全展示的结论。")
        possible = _POSSIBLE_KEY.search(self.previous + buf)
        end = max(0, possible.start() - len(self.previous)) if possible else len(buf)
        for key in self.keys:
            pos = buf.find(key[0], max(0, len(buf) - len(key) + 1))
            while 0 <= pos < end:
                if key.startswith(buf[pos:]):
                    end = pos
                    break
                pos = buf.find(key[0], pos + 1)
        self.pending = buf[end:]
        if end:
            self.previous = buf[end - 1]
        self.publish(buf[:end])


def _tool_fragments(calls: dict, parts: list, limit: int):
    for ordinal, part in enumerate(parts):
        index = part.get("index", ordinal)
        if type(index) is not int or not 0 <= index < limit or part.get("type") not in (None, "function"):
            raise TaskFailure("工具调用格式无效。")
        call = calls.setdefault(
            index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
        )
        if part.get("id"):
            if call["id"] and call["id"] != part["id"]:
                raise TaskFailure("工具调用编号无效。")
            call["id"] = part["id"]
        fn = part.get("function") or {}
        for key in ("name", "arguments"):
            if fn.get(key):
                call["function"][key] += fn[key]


def _chat(events: Iterator[dict], preview: _Preview, *, kimi: bool, limit: int) -> dict:
    texts, reasoning = [], []
    calls = {}
    usage = {}
    reason = None
    for event in events:
        usage.update(event.get("usage") or {})
        choices = event.get("choices")
        if not choices and event.get("usage"):  # Usage-only event after finish_reason.
            continue
        if choices == []:  # Some providers send an empty heartbeat.
            continue
        choice = choices[0]
        if len(choices) != 1 or choice.get("index", 0) != 0 or reason:
            raise ValueError
        reason = choice.get("finish_reason")
        delta = choice.get("delta") or {}
        if delta.get("refusal") or reason in {"content_filter", "sensitive", "network_error", "error"}:
            raise TaskFailure("模型服务未返回可展示的内容，请调整问题后重试。")
        parts = delta.get("tool_calls") or []
        if parts:
            _tool_fragments(calls, parts, limit)
        if kimi and delta.get("reasoning_content"):
            # Kimi requires this on the next API call for tool turns only.
            reasoning.append(delta["reasoning_content"])
        text = delta.get("content") or ""
        texts.append(text)
        preview.push(text, tool=bool(calls))
    if calls and max(calls) + 1 != len(calls):
        raise TaskFailure("工具调用格式无效。")
    if not reason:
        raise StreamInterrupted
    reply = {"role": "assistant", "content": "".join(texts)}
    if calls:
        reply["tool_calls"] = [calls[i] for i in range(len(calls))]
        if reasoning:
            reply["reasoning_content"] = "".join(reasoning)
    return {"choices": [{"finish_reason": reason, "message": reply}], "usage": usage}


def _claude(events: Iterator[dict], preview: _Preview) -> dict:
    blocks = []
    usage = {}
    reason = None
    active = None
    has_text = False
    for event in events:
        kind = event["type"]
        text = ""
        if kind == "message_start":
            usage.update(event["message"].get("usage") or {})
        elif kind == "content_block_start":
            if active is not None or event["index"] != len(blocks):
                raise ValueError
            active = event["content_block"]
            if active["type"] == "text":
                text = ("\n" if has_text else "") + active["text"]
                has_text = True
            elif active["type"] == "tool_use":
                active["arguments"] = ""
            elif active["type"] not in {"thinking", "redacted_thinking"}:
                raise ValueError
        elif kind in {"content_block_delta", "content_block_stop"}:
            if active is None or event["index"] != len(blocks):
                raise ValueError
            if kind == "content_block_stop":
                if active["type"] == "tool_use" and active["arguments"]:
                    active["input"] = json.loads(active.pop("arguments"))
                blocks.append(active)
                active = None
            elif active["type"] == "text" and event["delta"]["type"] == "text_delta":
                text = event["delta"]["text"]
                active["text"] += text
            elif active["type"] == "tool_use" and event["delta"]["type"] == "input_json_delta":
                active["arguments"] += event["delta"]["partial_json"]
            elif active["type"] not in {"thinking", "redacted_thinking"}:
                raise ValueError
        elif kind == "message_delta":
            usage.update(event.get("usage") or {})
            reason = event["delta"].get("stop_reason") or reason
        elif kind == "message_stop":
            if not reason or active is not None:
                raise StreamInterrupted
            return {"stop_reason": reason, "content": blocks, "usage": usage}
        preview.push(text, tool=active is not None and active["type"] == "tool_use")
    raise StreamInterrupted


def read_stream(
    response: httpx.Response, target: Target, publish: Publish | None, *, limit: int = LOOKUP_LIMIT
) -> dict:
    events = _events(response)
    preview = _Preview(target, publish)
    try:
        if target.provider.id == "anthropic":
            return _claude(events, preview)
        return _chat(events, preview, kimi=target.provider.id == "kimi", limit=limit)
    except httpx.HTTPError as exc:
        raise StreamInterrupted from exc
