"""Edit-budget and interface guidance, with local fixtures only."""

import json
from collections import Counter
from decimal import Decimal
from itertools import permutations
from types import SimpleNamespace

import httpx
import pytest
from bench.audit_multifile import RECOVERY, RECOVERY_STRESS, audit_completion, audit_recovery, audit_trace
from bench.live_multifile import PINNED, PairedMeter, restore_checkpoint, trial
from bench.multifile_cases import CASES, HIDDEN
from bench.multifile_metrics import EXAMPLE_CASES, FOCUS, LIMIT, prompt_digest, schedule
from codepilot.agent import INTERFACE_HINT, RETRY_HINT, WorkbenchAgent
from codepilot.context import SAFE_INPUT
from codepilot.interfaces import CONTRACT_HINT, EXAMPLE_HINT, interface_notes
from codepilot.patches import EditProject
from codepilot.tools import TaskFailure, ToolHint, tool_result
from conftest import approve, await_run, create, local_client, pending_endpoint, request_data
from test_context import expensive
from test_edit_recovery import modules, patch, reads
from test_live_repairs import response
from test_multifile import baseline
from test_patches import propose
from test_provider import KEY, call, reply


def replacement(file, old, new="updated"):
    return {"file": file, "operation": "replace", "old_text": old, "new_text": new}


def project_with_reads(tmp_path, text, end=100):
    root = modules(tmp_path / "sample")
    (root / "module1.py").write_bytes(text.encode())
    project = EditProject(root, "sample", KEY)
    for name in ("module0.py", "module1.py"):
        project.observe(project.plan("read_file", {"file": name, "end_line": end}))
    return project


@pytest.mark.parametrize(
    ("old", "new", "advice"),
    [
        ("L2|    return x", "new", "去掉"),
        ("def f(x):\n  return x", "new", "第 2 行"),
        ("return x", "new", "不唯一"),
        ("return x", "return x", "新旧内容相同"),
        ("private-placeholder", "new", "未匹配"),
        ("# header", "new", "重叠"),
    ],
)
def test_targeted_error_names_the_file_and_safe_location_only(tmp_path, old, new, advice):
    project = project_with_reads(tmp_path, "def f(x):\r\n    return x\r\n# header\n# return x\n")
    before = (project.root / "module1.py").read_bytes()
    edits = [
        replacement("module0.py", "number = 0"),
        replacement("module1.py", "# header"),
        replacement("module1.py", old, new),
    ]
    with pytest.raises(ToolHint) as error:
        propose(project, *edits)
    assert error.value.path == "module1.py" and advice in str(error.value)
    if advice != "重叠":
        assert "第 2 处" in str(error.value)
    assert all(s not in str(error.value) for s in ("private-placeholder", "return x", "# header"))
    assert project.patch is None and (project.root / "module1.py").read_bytes() == before
    assert (project.root / "module0.py").read_text(encoding="utf8") == "number = 0\n"


def test_unread_text_is_not_a_match_oracle_and_no_fuzzy_replacement(tmp_path):
    project = project_with_reads(tmp_path, "first\nsecret-one\nsecret-two\nsecret-two\n", end=1)
    errors = []
    for guessed in ("unseen-guess", "secret-one", "secret-two", "first\nsecret-one"):
        with pytest.raises(ToolHint) as error:
            propose(project, replacement("module1.py", guessed))
        errors.append(str(error.value))
    assert len(set(errors)) == 1 and "完整读取" in errors[0]
    assert not project.patch and project.seen["module1.py"] == {1}
    project.exclude("module1.py")
    for first in ["module0.py", "acceptance/blocked.py"]:
        with pytest.raises(TaskFailure, match="授权范围") as error:
            propose(project, replacement(first, "unmatched"), replacement("module1.py", "first"))
        assert "module1" not in str(error.value) and not isinstance(error.value, ToolHint)


def test_failed_change_corrected_within_same_budget_without_replaying_unsafe_fields(db):
    requests = []
    bad = call(
        9,
        "propose_patch",
        summary="修复",
        changes=[
            replacement("module0.py", "number = 0"),
            replacement("module1.py", "private-placeholder"),
        ],
    )
    queue = [reply(calls=reads(2)), reply(calls=[bad]), reply(calls=[patch(0, 1)])]

    def send(req):
        requests.append(json.loads(req.content))
        return queue.pop(0)

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        root = modules(client.test_root)
        path = create(client, request_data(intent="edit", allow_project=True, max_calls=3))
        run = await_run(client, path, "completed")
        assert run["patch"]["files"] == 2 and run["patch"]["status"] == "pending"
        assert len(requests) == len(run["rounds"]) == 3 and not queue
        assert INTERFACE_HINT not in str(requests[0]) and RETRY_HINT not in str(requests[1])
        assert "最后一次查询机会" in str(requests[1]) and INTERFACE_HINT in str(requests[1])
        last = requests[-1]
        assert RETRY_HINT in str(last) and "查询已结束" in str(last)
        assert [t["function"]["name"] for t in last["tools"]] == ["propose_patch"]
        op = run["rounds"][1]["actions"][0]
        assert op["path"] == "module1.py" and "未匹配" in op["warning"]
        assert op["warning"] in str(last)
        assert "private-placeholder" not in str(requests) + str(run)
        assert (root / "module0.py").read_text(encoding="utf8") == "number = 0\n"


def test_guidance_survives_compaction_but_does_not_enter_the_summary(db):
    requests = []
    queue = [expensive(*reads(2)), reply("已有两个模块。"), reply(calls=reads(1)), reply(calls=[patch(0, 1)])]

    def send(req):
        requests.append(json.loads(req.content))
        return queue.pop(0)

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        modules(client.test_root)
        path = create(client, request_data(intent="edit", allow_project=True, max_calls=4))
        run = await_run(client, path, "completed")
        assert len(requests) == 4 and run["rounds"][1]["kind"] == "summary"
        assert INTERFACE_HINT not in str(requests[1]) and "tools" not in requests[1]
        assert INTERFACE_HINT in str(requests[2]) and "最后一次查询机会" in str(requests[2])
        assert "查询已结束" in str(requests[3])


def test_optional_hints_never_displace_read_evidence_or_the_remaining_budget(db, monkeypatch):
    requests = []
    queue = [reply(calls=reads(2)), reply(calls=[patch(0, 1)])]
    monkeypatch.setattr(
        WorkbenchAgent, "interface_hint", lambda self, selected: "optional-advice " * SAFE_INPUT
    )

    def send(req):
        requests.append(json.loads(req.content))
        return queue.pop(0)

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        modules(client.test_root)
        path = create(client, request_data(intent="edit", allow_project=True, max_calls=3))
        run = await_run(client, path, "completed")
        assert len(requests) == 2 and run["patch"]["files"] == 2
        last = str(requests[1]["messages"])
        assert "含本次还剩 2 次请求" in last and "optional-advice" not in last
        assert "number = 0" in last and "number = 1" in last


def test_terminal_warning_identifies_only_the_read_target_and_preserves_usage(db):
    messages = []
    bad = call(
        9,
        "propose_patch",
        summary="修复",
        changes=[replacement("module0.py", "number = 0"), replacement("module1.py", "not-visible")],
    )

    def send(req):
        messages.append(json.loads(req.content))
        return reply(calls=reads(2) if len(messages) == 1 else [bad])

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        modules(client.test_root)
        path = create(client, request_data(intent="edit", allow_project=True, max_calls=4))
        run = await_run(client, path, "failed")
        assert "module1.py" in run["error"] and "module0.py" not in run["error"]
        assert "not-visible" not in str(messages) + str(run)
        assert "检查失败的替换项" in str(messages[-1]) and "改用其他关键词" not in str(messages[-1])
        assert len(messages) == 4 and not run["patch"] and run["rounds"][-1]["usage"]["completion"] == 10


@pytest.mark.parametrize("intent", ["ask", "edit"])
def test_denied_read_is_not_another_module(db, intent):
    requests = []
    queue = [reply(calls=reads(2)), reply("完成。")]

    def send(req):
        requests.append(json.loads(req.content))
        return queue.pop(0)

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        modules(client.test_root)
        path = create(client, request_data(intent=intent, max_calls=3))
        step = await_run(client, path)
        client.post(pending_endpoint(path, step), json={"allow": False}).raise_for_status()
        approve(client, path, await_run(client, path, revision=step["revision"]))
        await_run(client, path, "completed")
        assert INTERFACE_HINT not in str(requests) and "number = 0" not in str(requests)
        assert ("最后一次查询机会" in str(requests)) == (intent == "edit")


def test_focus_fixed_from_previous_failures_and_counterbalanced_without_changing_tickets():
    prior = [json.loads(p.read_text(encoding="utf8")) for p in (RECOVERY, RECOVERY_STRESS)]
    assert FOCUS == {
        (r["id"], r["scenario"])
        for d in prior
        for r in d["rows"]
        if r["arm"] == "after" and not r["verified"]
    }
    for name, pairs in (
        ("completion", 20),
        ("contracts", 20),
        ("contracts-stress", 10),
        ("contracts-examples", 12),
        ("contracts-focus", 14),
    ):
        plan = list(schedule(name))
        assert len(plan) == 2 * pairs and prompt_digest(name) == PINNED[name]
        assert PairedMeter("peak", Decimal(1), experiment=name).max_requests == 2 * pairs * LIMIT
        assert Counter(arm for _, _, arm in plan[::2]) == {"before": pairs // 2, "after": pairs // 2}
        for a, b in zip(plan[::2], plan[1::2], strict=True):
            assert a[:2] == b[:2] and a[2] != b[2]
    assert Counter((c.id, s, a) for c, s, a in plan[::2]) == {
        (c, s, a): 1 for c, s in FOCUS for a in ("before", "after")
    }
    examples = list(schedule("contracts-examples"))
    assert Counter((s, a) for c, s, a in examples[::2]) == {
        (s, a): 2 for s in ("regular", "repeat", "runbook") for a in ("before", "after")
    }
    assert FOCUS <= {(c.id, s) for c, s, _ in examples}


@pytest.mark.parametrize("experiment", ["completion", "contracts"])
def test_meter_measures_delivered_hints_and_no_holdout_inputs(tmp_path, experiment):
    case = CASES[0]
    first, second = list(case.files)[:2]
    rows = []
    for arm in ("before", "after"):
        queue = [
            [call(i, "read_file", file=name) for i, name in enumerate([first, second])],
            [call(3, "propose_patch", summary="修复", changes=[replacement(first, "missing-value")])],
            None,
        ]

        def send(req, queue=queue):
            data = json.loads(req.content)
            assert HIDDEN not in str(data) and "test_combined" not in str(data)
            assert "missing-value" not in str(data)
            return response(queue.pop(0))

        meter = PairedMeter("peak", Decimal(1), send=send, experiment=experiment)
        row = trial(tmp_path / arm, case, "regular", arm, meter, KEY, baseline(), {})
        rows.append(row)
        audit_trace(row)
        audit_recovery(row, completion=True)
        audit_completion(row, contracts=meter.contracts)
        assert row["calls"][1].get("contract_hint", False) is (meter.contracts and arm == "after")
        assert row["trace"][1]["rejection"] == ("unmatched" if arm == "after" else "unmatched_or_ambiguous")
        assert row["calls"][1]["interface_hint"] is (arm == "after")
        assert row["calls"][2]["retry_hint"] is (arm == "after")
        assert "missing-value" not in str(row) and first not in str(row) and not queue
    assert rows[0]["calls"][0]["request_sha256"] == rows[1]["calls"][0]["request_sha256"]
    for field in ("interface_hint", "retry_hint", "last_lookup_hint", "final_hint"):
        row["calls"][2][field] ^= True
        with pytest.raises(ValueError, match="hint"):
            audit_completion(row)
        row["calls"][2][field] ^= True


def visible(name, source):
    lines = source.splitlines()
    result = "\n".join(f"L{i}|{line}" for i, line in enumerate(lines, 1))
    body = {"status": "done", "file": name, "result": result, "start_line": 1}
    return {"role": "tool", "content": json.dumps(body)}


@pytest.mark.parametrize("case_id", sorted(EXAMPLE_CASES))
def test_actual_example_delivery_is_metered_without_disclosing_the_holdouts(tmp_path, case_id):
    case = next(c for c in CASES if c.id == case_id)
    initial = set()
    for experiment, arm, active in (
        ("contracts-examples", "before", False),
        ("contracts", "after", False),
        ("contracts-examples", "after", True),
    ):
        bodies = []
        reads = [call(i, "read_file", file=name) for i, name in enumerate(case.files)]

        def send(req, bodies=bodies, reads=reads):
            bodies.append(json.loads(req.content))
            return response(reads if len(bodies) == 1 else None)

        meter = PairedMeter("peak", Decimal(1), send=send, experiment=experiment)
        row = trial(tmp_path / (experiment + arm), case, "regular", arm, meter, KEY, baseline(), {})
        assert len(bodies) == 2
        initial.add(row["calls"][0]["request_sha256"])
        assert EXAMPLE_HINT not in str(bodies[0])
        assert (EXAMPLE_HINT in str(bodies[1])) == active
        assert HIDDEN not in str(bodies)
        assert all("test_" + title not in str(bodies) for title, _, _ in case.hidden)
        assert row["calls"][1].get("example_hint", False) == active
        audit_completion(row, contracts=True, examples=meter.examples)
        if meter.examples:
            row["calls"][0]["example_hint"] = True
            with pytest.raises(ValueError, match="Example"):
                audit_completion(row, contracts=True, examples=True)
    assert len(initial) == 1


def test_python_notes_only_describe_retained_read_results_and_shapes(tmp_path, monkeypatch):
    source = {
        "flow.py": "from core import pick as select\ndef run(a, b):\n    entries = []\n    entries.append((a, b))\n    return select(entries)\n",
        "core.py": 'def pick(values):\n    return "DO_NOT_EXPORT"  # not part of a signature\n\ndef hidden_function(): pass\n',
    }
    for path, body in source.items():
        (tmp_path / path).write_text(body, encoding="utf8")
    project = EditProject(tmp_path, "sample", KEY)
    selected = []
    for name, end in (("flow.py", 5), ("core.py", 2)):
        op = project.plan("read_file", {"file": name, "end_line": end})
        op.result = project.observe(op)
        op.status = "done"
        selected.append({"role": "tool", "content": tool_result(op)})
    monkeypatch.setattr(project, "_read", lambda _: pytest.fail("Unexpected new lookup"))
    note = interface_notes(selected, project)
    assert CONTRACT_HINT in note and "flow.run → core.pick(values)" in note and "2 元组 (a, b)" in note
    assert "DO_NOT_EXPORT" not in note and "hidden_function" not in note
    example = interface_notes(selected, project, examples=True)
    assert example.startswith(note) and "pick([(a, b)])" in example
    assert "DO_NOT_EXPORT" not in example and "hidden_function" not in example
    assert not interface_notes(selected[:1], project)
    assert not interface_notes([{**selected[0], "role": "user"}, selected[1]], project)
    assert not interface_notes([selected[0], visible("core.py", source["core.py"])], project)
    project.exclude("core.py")
    assert not interface_notes(selected, project)
    assert not interface_notes(selected, project, examples=True)


@pytest.mark.parametrize("expr", ["chunks[1]", "chunks['PRIVATE']", "chunks[index]", "chunks[False]"])
def test_first_item_examples_require_a_direct_visible_binding(expr):
    project = SimpleNamespace(seen={"main.py": set(range(1, 10)), "lib.py": {1, 2}}, excluded=set())

    def example(index, extra=""):
        source = (
            "from lib import split as cut, parse\ndef run(raw):\n    chunks = cut(raw)\n"
            f"    {extra}\n    return parse({index})"
        )
        return interface_notes(
            [
                visible("main.py", source),
                visible("lib.py", "def split(raw): return []\ndef parse(item): return item"),
            ],
            project,
            examples=True,
        )

    assert "cut(…)[0] → parse 的 item" in example("chunks[0]")
    assert EXAMPLE_HINT not in example("chunks[0]", "chunks = another(raw)")
    assert "PRIVATE" not in example(expr) and EXAMPLE_HINT not in example(expr)


@pytest.mark.parametrize(
    "prefix",
    [
        "def run(pick):",
        "def run():\n    pick = lambda: 4",
        "def run(:",
        "def run():\n    from another import pick",
        "def run():\n    def pick(): return 4",
        "pick = unknown\ndef run():",
        "from another import pick\ndef run():",
    ],
)
def test_shadowed_or_invalid_python_does_not_create_an_interface(prefix):
    project = SimpleNamespace(seen={"flow.py": set(range(1, 20)), "core.py": {1}}, excluded=set())
    selected = [
        visible("flow.py", "from core import pick\n" + prefix + "\n    return pick()"),
        visible("core.py", "def pick(): return 1"),
    ]
    assert not interface_notes(selected, project)


def test_interface_notes_skip_conflicting_shapes_and_nested_scopes():
    project = SimpleNamespace(seen={"flow.py": set(range(1, 20)), "core.py": {1, 2}}, excluded=set())
    selected = [
        visible(
            "flow.py",
            "from core import pick, other\ndef run(x, y):\n    a = []\n    a.append((x, y))\n    a.append((x, y, x))\n    def hidden(): other(a)\n    return pick(a)",
        ),
        visible("core.py", "def pick(items): return 1\ndef other(items): return 2"),
    ]
    note = interface_notes(selected, project)
    assert "items 为 list" in note and "元组" not in note and "core.other" not in note


def test_all_synthetic_examples_have_visible_module_edges_without_reading_independent_tests():
    for case in CASES:
        files = {name: case.tree()[name].decode() for name in case.files}
        project = SimpleNamespace(
            seen={k: set(range(1, len(v.splitlines()) + 1)) for k, v in files.items()}, excluded=set()
        )
        result = interface_notes([visible(k, v) for k, v in files.items()], project)
        extended = interface_notes([visible(k, v) for k, v in files.items()], project, examples=True)
        assert extended.startswith(result) and len(extended) <= 800
        assert (EXAMPLE_HINT in extended) == (case.id in EXAMPLE_CASES)
        assert (extended != result) == (case.id in EXAMPLE_CASES)
        if case.id in ("orders", "ttl-lru"):
            assert "内置字典" in extended
        assert result.startswith(CONTRACT_HINT) and len(result) < 800
        assert HIDDEN not in result and all("test_" + name not in result for name, _, _ in case.hidden)
        if case.id == "ttl-lru":
            assert "items 为 dict" in result
        if case.id == "routes":
            assert "2 元组 (pattern, params)" in result


def test_example_cohort_covers_every_eligible_subset_and_read_order():
    """Do not select example tickets just because an earlier proposal failed."""
    eligible = set()
    for case in CASES:
        tree = case.tree()
        files = {name: tree[name].decode() for name in case.files}
        reads = {name: visible(name, text) for name, text in files.items()}
        visible_lines = {name: set(range(1, len(t.splitlines()) + 1)) for name, t in files.items()}
        for size in range(len(reads) + 1):
            for order in permutations(reads, size):
                messages = [reads[name] for name in order]
                project = SimpleNamespace(seen={k: visible_lines[k] for k in order}, excluded=set())
                basic = interface_notes(messages, project)
                extended = interface_notes(messages, project, examples=True)
                assert extended.startswith(basic) and len(extended) <= 800
                if extended != basic:
                    assert EXAMPLE_HINT in extended and basic and size >= 2
                    eligible.add(case.id)
    assert eligible == EXAMPLE_CASES


def test_resume_preserves_cost_and_only_accepts_connect_failures(tmp_path):
    from bench.live_multifile import MODEL, PARAMETERS, PRICE_URL, VERSION, now
    from bench.multifile_metrics import summary

    name = "contracts"
    controls = baseline()
    row = {
        "id": "invoice",
        "scenario": "regular",
        "arm": "before",
        "reason": "ConnectError",
        "calls": [
            dict(
                model=MODEL,
                at=now(),
                request_sha256="0" * 64,
                elapsed_ms=4,
                prompt=100,
                completion=10,
                hit=60,
                miss=40,
                cost_cny="0.00016240",
            )
        ],
    }
    data = dict(
        mode="paired-live",
        version=VERSION,
        model=MODEL,
        parameters=PARAMETERS,
        started_at=now(),
        corpus_sha256=controls["corpus_sha256"],
        image=controls["image"],
        tariff="peak",
        price_url=PRICE_URL,
        budget_cny="0.85",
        cny_per_million=["0.04", "2", "8"],
        rows=[],
        candidates={},
        complete=False,
        experiment=name,
        prompt_sha256=PINNED[name],
        cost_cny="0.00016240",
        summary=summary([], "peak", name),
        interrupted=row,
    )
    checkpoint = tmp_path / "partial.json"

    def resume():
        checkpoint.write_text(json.dumps(data), encoding="utf8")
        meter = PairedMeter(
            "peak", Decimal("0.85"), send=lambda _: pytest.fail("Unexpected external call"), experiment=name
        )
        return restore_checkpoint(checkpoint, controls, meter, name, Decimal("0.85")), meter

    report, meter = resume()
    assert report["network_stops"] == [dict(row, position=0)]
    assert meter.spent == 16240 and meter.records == row["calls"]
    assert "interrupted" not in report and report["balance_base_cny"] == data["cost_cny"]
    row["reason"] = "ReadTimeout"
    with pytest.raises(ValueError, match="interruption"):
        resume()
    row["reason"] = "ConnectError"
    data["cost_cny"] = "0"
    with pytest.raises(ValueError, match="total"):
        resume()
