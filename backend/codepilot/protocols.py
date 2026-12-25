"""Translate the agent's chat messages at the HTTP boundary only."""

import json

from .catalog import Target
from .tools import TaskFailure


def _claude_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    system = []
    turns = []
    for msg in messages:
        role = msg["role"]
        if role == "system":
            system.append(msg["content"])
            continue
        if role == "tool":
            # All results of a parallel tool-use turn must precede other user content.
            if not turns or turns[-1]["role"] != "user":
                turns.append({"role": "user", "content": []})
            turns[-1]["content"].append(
                {
                    "type": "tool_result",
                    "tool_use_id": msg["tool_call_id"],
                    "content": msg["content"],
                }
            )
            continue
        blocks = []
        if msg.get("content"):
            blocks.append({"type": "text", "text": msg["content"]})
        for call in msg.get("tool_calls", []):
            fn = call["function"]
            blocks.append(
                {
                    "type": "tool_use",
                    "id": call["id"],
                    "name": fn["name"],
                    "input": json.loads(fn["arguments"]),
                }
            )
        if turns and role == turns[-1]["role"] == "user":
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": blocks})
    return "\n\n".join(system), turns


def build_request(
    target: Target, messages: list[dict], tools: list[dict], *, summary: bool
) -> tuple[dict, dict]:
    provider = target.provider.id
    limit = 480 if summary and provider != "kimi" else target.provider.output_limit
    body = {"model": target.model, "messages": messages, "max_tokens": limit}
    if not summary:
        body["stream"] = True
        if provider in {"deepseek", "openai", "qwen"}:
            body["stream_options"] = {"include_usage": True}
    if provider == "anthropic":
        body["system"], body["messages"] = _claude_messages(messages)
        if tools:
            body["tools"] = [
                {"name": fn["name"], "description": fn["description"], "input_schema": fn["parameters"]}
                for fn in (t["function"] for t in tools)
            ]
        return {"x-api-key": target.key, "anthropic-version": "2023-06-01"}, body

    if tools:
        body["tools"] = tools
    if provider == "openai":
        body.update(max_completion_tokens=body.pop("max_tokens"), reasoning_effort="none", store=False)
    elif provider == "qwen":
        body["enable_thinking"] = False
    elif provider in {"deepseek", "zhipu"}:
        body["thinking"] = {"type": "disabled"}
    elif provider == "kimi":
        body["reasoning_effort"] = "low"
    return {"Authorization": f"Bearer {target.key}"}, body


def claude_response(data: dict) -> dict:
    reason = data["stop_reason"]
    if reason not in {"end_turn", "stop_sequence", "tool_use", "max_tokens"}:
        raise TaskFailure("Claude 未能完成回复，请调整问题后重试。")
    texts, calls = [], []
    for item in data["content"]:
        if item["type"] == "text":
            texts.append(item["text"])
        elif item["type"] == "tool_use":
            calls.append(
                {
                    "id": item["id"],
                    "type": "function",
                    "function": {"name": item["name"], "arguments": json.dumps(item["input"])},
                }
            )
        elif item["type"] not in {"thinking", "redacted_thinking"}:
            raise TaskFailure("Claude 返回了不支持的内容类型。")
    if reason != "max_tokens" and (reason == "tool_use") != bool(calls):
        raise TaskFailure("Claude 工具调用不完整，已停止本次任务。")
    usage = data.get("usage") or {}
    return {
        "choices": [
            {
                "finish_reason": "length" if reason == "max_tokens" else reason,
                "message": {"content": "\n".join(texts), "tool_calls": calls},
            }
        ],
        "usage": {
            "prompt_tokens": usage.get("input_tokens"),
            "completion_tokens": usage.get("output_tokens"),
        },
    }
