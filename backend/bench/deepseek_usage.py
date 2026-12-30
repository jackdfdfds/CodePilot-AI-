"""Measure real Flash responses at the HTTP boundary, including invalid proposals.

Rates are CNY/million tokens from https://api-docs.deepseek.com/zh-cn/quick_start/pricing/
on 2026-12-28. Use integer 1e-8 CNY units throughout. No request or reply bodies
are written to the measurement log.
"""

import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from time import monotonic

import httpx
from codepilot.catalog import DEEPSEEK
from codepilot.streaming import _events

SCALE = 100_000_000
RATES = {"peak": (4, 200, 800), "offpeak": (2, 100, 400)}  # hundredths per million
MODEL = "deepseek-flash"
PRICE_URL = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
BALANCE_URL = "https://api.deepseek.com/user/balance"


class MeterError(Exception):
    """No retries of a possibly billable operation."""


def money(amount: int) -> str:
    return f"{Decimal(amount) / SCALE:.8f}"


def balance(key: str) -> Decimal:
    with httpx.Client(timeout=12, trust_env=False) as client:
        response = client.get(BALANCE_URL, headers={"Authorization": "Bearer " + key})
        response.raise_for_status()
        entries = response.json()["balance_infos"]
    if len(entries) != 1 or entries[0]["currency"] != "CNY":
        raise MeterError("Expected a CNY account")
    return Decimal(entries[0]["total_balance"])


def _tool_names(turn, names):
    # Malformed tool metadata must not prevent recording otherwise billable
    # usage. Decode no arguments and keep at most a short name per index.
    calls = turn.get("tool_calls") if isinstance(turn, dict) else None
    if not calls:
        return
    if not isinstance(calls, list):
        names[-1] = "other"
        return
    for i, item in enumerate(calls):
        call = item if isinstance(item, dict) else {}
        index = call.get("index", i)
        if type(index) is not int or index < 0:
            names[-1] = "other"
            continue
        fn = call.get("function")
        part = fn.get("name") if isinstance(fn, dict) else None
        names[index] = (names.get(index, "") + (part if isinstance(part, str) else ""))[:32]


def read_usage(response: httpx.Response, tariff: str, *, inspect_tools=False) -> dict:
    media = response.headers.get("content-type", "").split(";")[0].strip().lower()
    events = _events(response) if media == "text/event-stream" else [response.json()]
    usage = {}
    models = set()
    names = {}
    finish = None
    for event in events:
        if event.get("model"):
            models.add(event["model"])
        usage.update(event.get("usage") or {})
        if inspect_tools and isinstance(event.get("choices"), list):
            for choice in event["choices"]:
                if not isinstance(choice, dict):
                    continue
                finish = choice.get("finish_reason") or finish
                _tool_names(choice.get("delta") or choice.get("message"), names)
    if len(models) != 1 or not re.fullmatch(r"deepseek-[a-z0-9.-]*flash[a-z0-9.-]{0,32}", next(iter(models))):
        raise MeterError("Missing or unexpected response model")
    fields = ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens")
    if any(type(usage.get(k)) is not int or usage[k] < 0 for k in fields):
        raise MeterError("Missing token or cache counters")
    prompt, completion, hit, miss = (usage[k] for k in fields)
    if hit + miss != prompt or usage.get("total_tokens", prompt + completion) != prompt + completion:
        raise MeterError("Inconsistent usage counters")
    per_hit, per_miss, per_output = RATES[tariff]
    amount = hit * per_hit + miss * per_miss + completion * per_output
    result = dict(
        model=next(iter(models)),
        prompt=prompt,
        completion=completion,
        hit=hit,
        miss=miss,
        cost_cny=money(amount),
    )
    if inspect_tools:
        # Count even batches the application rejects. Never log arbitrary model
        # strings, argument values, raw call IDs or private reasoning.
        known = {"list_files", "search_code", "read_file", "propose_patch"}
        result.update(
            streamed=media == "text/event-stream",
            finish=finish if finish in ("tool_calls", "stop", "length") else "other",
            returned_tools=[name if name in known else "other" for _, name in sorted(names.items())],
        )
    return result


class Meter(httpx.BaseTransport):
    """One experiment, one sequential runner, only the fixed DeepSeek endpoint."""

    inspect_tools = False

    def __init__(self, tariff: str, budget: Decimal, *, send=None, max_requests: int = 90):
        if tariff not in RATES or not Decimal(0) < budget <= 1:
            raise ValueError("Choose a supported rate and a budget of at most 1 CNY")
        if type(max_requests) is not int or not 1 <= max_requests <= 320:
            raise ValueError("Expected a request limit between 1 and 320")
        self.max_requests = max_requests
        self.tariff = tariff
        self.limit = int(budget * SCALE)
        self.spent = 0
        self.records = []
        self.failure = ""
        self.send = send or self._send

    @staticmethod
    def _send(request):
        # No redirects, proxy configuration or automatic retries. Keep the original
        # streaming protocol and buffer a single bounded model response for counting.
        with httpx.HTTPTransport(trust_env=False, retries=0) as transport:
            response = transport.handle_request(request)
            response.read()
            return response

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            body = json.loads(request.content)
            if (
                self.failure
                or request.method != "POST"
                or str(request.url) != DEEPSEEK.url
                or body["model"] != MODEL
                or body["thinking"] != {"type": "disabled"}
                or not 0 < body["max_tokens"] <= DEEPSEEK.output_limit
                or len(self.records) >= self.max_requests
            ):
                raise MeterError("Unexpected model, endpoint, limits or previous failure")
            # Reserve uncached peak input at one token per byte plus framing,
            # and the full output allowance before making each paid request.
            _, cold, output = RATES["peak"]
            reserve = (len(request.content) + 4096) * cold + body["max_tokens"] * output
            if self.spent + reserve > self.limit:
                raise MeterError("Budget guard stopped before sending")
            began = monotonic()
            response = self.send(request)
            ms = round(1000 * (monotonic() - began))
            if response.status_code != 200:
                raise MeterError(f"Provider HTTP {response.status_code}")
            result = read_usage(response, self.tariff, inspect_tools=self.inspect_tools)
            if self.records and self.records[-1]["model"] != result["model"]:
                raise MeterError("Response model changed during the experiment")
            self.spent += int(Decimal(result["cost_cny"]) * SCALE)
            server_date = response.headers.get("date")
            at = parsedate_to_datetime(server_date) if server_date else datetime.now(timezone.utc)
            self.records.append(dict(at=at.isoformat(), elapsed_ms=ms, **result))
            # Replay the same bytes to the application's ordinary SSE decoder.
            return httpx.Response(
                200,
                headers={"content-type": response.headers.get("content-type", "application/json")},
                stream=httpx.ByteStream(response.content),
            )
        except Exception as exc:
            self.failure = str(exc) if isinstance(exc, MeterError) else type(exc).__name__
            raise httpx.TransportError("Measurement stopped", request=request) from None
