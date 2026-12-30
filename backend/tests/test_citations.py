"""The provider sees numbered pages. Users only see positions supported by the actual reads."""

import json
import sqlite3
from contextlib import closing

import httpx
import pytest
from codepilot.citations import check_citations
from codepilot.patches import Patch, describe
from codepilot.schema import Action, CreateRequest, Round
from codepilot.store import Store
from codepilot.tools import tool_result
from conftest import await_run, create, local_client, register_project, request_data
from test_provider import call, reply


def read(text, start=1, file="src/cost.py", **overrides):
    return Action.model_validate(
        {
            "tool": "read_file",
            "file": file,
            "command": "read_file()",
            "label": "读取",
            "status": "done",
            "result": text,
            "start_line": start,
            "end_line": start + 159,
            **overrides,
        }
    )


def steps(*actions):
    return [Round(number=1, title="读取", actions=list(actions))]


def test_numbered_model_page_keeps_source_and_actual_bounds():
    source = read("    if x:\n\n        return x\n", 37)
    original = source.model_dump()
    payload = json.loads(tool_result(source))
    assert payload["result"] == "L37|    if x:\nL38|\nL39|        return x\nL40|"
    assert payload["start_line"] == 37 and payload["end_line"] == 40
    assert source.model_dump() == original
    assert json.loads(tool_result(read("", start=41)))["end_line"] is None
    for op in [read("ignored", status="rejected"), read("src/cost.py", tool="list_files")]:
        assert json.loads(tool_result(op))["result"] == op.result


def test_wrong_line_with_unique_literal_is_repaired_not_guessed():
    page = read("def fee(total):\n    if total > LIMIT:\n        return 0\n    return COST", 48)
    result, omitted = check_citations(
        "`src/cost.py:48` 的 `total > LIMIT`，src/cost.py:50 返回 12。`./src/cost.py#L49` 的 `return COST`。",
        steps(page, read("    return COST", 51), read("return COST", 5, "other/cost.py")),
    )
    assert (
        result
        == "`src/cost.py:49` 的 `total > LIMIT`，src/cost.py 返回 12。`./src/cost.py#L51` 的 `return COST`。"
    )
    assert omitted == 1


def test_locations_in_code_and_urls_are_not_rewritten():
    text = (
        "示例 `print('src/cost.py:89')`，`12:30` 或 127.0.0.1:8765。\n"
        "https://example.org/src/cost.py:89 [文档](https://example.org/src/cost.py#L40)\n"
        "[相对链接](src/cost.py#L12) 和 ``命令 src/cost.py:99``\n"
        "```python\nsrc/cost.py:89\n```\n"
        "~~~text\n`src/cost.py:4`\n~~~\n"
        "    src/cost.py:3\n"
    )
    assert check_citations(text, []) == (text, 0)


def test_unique_call_and_preceding_quote_are_separate_from_the_definition():
    program = "def freight(value):\n    return value\n\nfee = freight(amount)\nprint(fee)"
    question = "`src/cost.py:1` 调用 `freight(123)`。`return value`（见 `src/cost.py:4`）。"
    assert check_citations(question, steps(read(program))) == (
        "`src/cost.py:4` 调用 `freight(123)`。`return value`（见 `src/cost.py:2`）。",
        0,
    )
    more = steps(read(program + "\nother = freight(credit)"))
    assert check_citations("`src/cost.py:1` 调用 `freight(123)`。", more) == (
        "src/cost.py 调用 `freight(123)`。",
        1,
    )


def test_patch_does_not_reassign_a_reference_to_an_unmodified_line():
    original = "LIMIT = 12\nif x > LIMIT:\n    return 0"
    patched = original.replace("x > LIMIT", "x >= LIMIT")
    patch = Patch(root_id=(1, 2), files=[describe("src/cost.py", original, patched, 420)])
    response = "`src/cost.py:1` 定义了 `LIMIT`，修改 src/cost.py:3。"
    assert check_citations(response, steps(read(original)), patch) == (
        "`src/cost.py:1` 定义了 `LIMIT`，修改 `src/cost.py:2`。",
        0,
    )


@pytest.mark.parametrize(
    "op",
    [
        read("return COST", status="rejected"),
        read("return COST", status="failed"),
        read("return COST", warning="第 1 行超过字符上限，仅展示前 8000 个字符。"),
        read("return COST", tool="search_code"),
        read("return COST", file="other/cost.py"),
        read("return COST", start=2),
        read(""),
    ],
)
def test_missing_permission_truncation_or_unread_lines_have_no_precise_link(op):
    assert check_citations("`src/cost.py:1` 的 `return COST`。", steps(op)) == (
        "src/cost.py 的 `return COST`。",
        1,
    )


def test_unread_gaps_and_conflicting_or_ambiguous_reads_do_not_create_evidence():
    ranges = steps(read("a\nb", 20), read("c\nd", 23))
    answer = "`src/cost.py:20-21`，`src/cost.py#L20-L24`，`src/cost.py:21-20`。"
    assert check_citations(answer, ranges) == ("`src/cost.py:20-21`，src/cost.py，src/cost.py。", 2)
    for reads in [steps(read("a\nreturn x\nreturn x")), steps(read("a\nreturn x"), read("return y", 2))]:
        assert check_citations("`src/cost.py:1` 的 `return x`", reads) == ("src/cost.py 的 `return x`", 1)


def test_spaces_and_non_ascii_paths():
    path = "源码/测试 代码.py"
    answer = f"`{path}:6` 的 `return x`。"
    assert check_citations(answer, steps(read("a\nreturn x", 6, path))) == (answer.replace(":6", ":7"), 0)
    assert check_citations(answer, []) == (f"{path} 的 `return x`。", 1)


@pytest.mark.parametrize("stopped", [True, False])
def test_stopped_or_interrupted_stream_also_checks_the_saved_prefix(db, stopped):
    with closing(Store(db, lambda: None)) as store:
        run, _ = store.create(CreateRequest.model_validate(request_data()), "test", "project")
        with store.update(run.id, "model.requested") as current:
            current.rounds = steps(read("def f():\n    return result"))
        store.stream(run.id, "`src/cost.py:1` 的 `return result`。")
        if stopped:
            store.cancel(run.id)
        else:
            assert store.keep_interrupted_answer(run.id)
        final = store.get(run.id)
        assert final.status == ("cancelled" if stopped else "incomplete")
        assert final.answer == "`src/cost.py:2` 的 `return result`。"
        assert final.unverified_citations == 0


def test_patch_anchor_requires_a_single_real_replacement_in_the_read_page():
    original = "a\nb\nc"
    text = "将 src/cost.py:1 改为 `new_value`。"
    for after, expected, omitted in [
        ("a\nnew_value\nc", "`src/cost.py:2`", 0),
        ("a\nnew_value\nnew_value", "src/cost.py", 1),
    ]:
        patch = Patch(root_id=(1, 2), files=[describe("src/cost.py", original, after, 420)])
        result = check_citations(text, steps(read(original)), patch)
        assert result == (f"将 {expected} 改为 `new_value`。", omitted)
        assert check_citations(text, steps(read("a")), patch) == ("将 src/cost.py 改为 `new_value`。", 1)


def test_model_history_and_legacy_answer_are_checked_without_rereading_files(db):
    requests = []
    original = "`range_parser.py:1` 的 `return x`。`range_parser.py:2` 返回 999。"
    corrected = "`range_parser.py:3` 的 `return x`。range_parser.py 返回 999。"

    def provider(request):
        requests.append(json.loads(request.content)["messages"])
        if len(requests) == 1:
            return reply(calls=[call(1, "read_file", file="range_parser.py")])
        if len(requests) == 2:
            return reply(original)
        return reply("沿用 `range_parser.py:1` 的结果。")

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        ws = register_project(client)
        file = client.test_root / "range_parser.py"
        file.write_bytes(b"def parse(x):\r\n    # private context\r\n    return x\r\n")
        path = create(client, request_data(workspace_id=ws, allow_project=True))
        first = await_run(client, path, "completed")
        assert first["answer"] == corrected and first["unverified_citations"] == 1
        assert "L3|    return x" in requests[1][-1]["content"]
        assert (
            first["rounds"][0]["actions"][0]["result"] == "def parse(x):\n    # private context\n    return x"
        )
        file.write_text("return 999", encoding="utf-8")
        path2 = create(client, request_data(workspace_id=ws, parent_id=first["id"]))
        second = await_run(client, path2, "completed")
        assert second["answer"] == "沿用 range_parser.py 的结果。" and second["unverified_citations"] == 1
        assert len(requests) == 3
        prompt = requests[-1][1]["content"]
        assert "range_parser.py:" not in prompt and "private context" not in prompt and "return x" in prompt

    # Recreate a pre-fix row. Querying it must not rewrite the saved document.
    with closing(sqlite3.connect(db)) as conn, conn:
        row = json.loads(conn.execute("SELECT document FROM runs WHERE id=?", (first["id"],)).fetchone()[0])
        assert row["answer"] == corrected
        row.pop("unverified_citations")
        row["answer"] = original
        raw = json.dumps(row)
        conn.execute("UPDATE runs SET document=? WHERE id=?", (raw, first["id"]))
    with local_client(db) as client:
        assert client.get(path).json()["answer"] == corrected
        assert client.get(path2).json()["answer"] == second["answer"]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT document FROM runs WHERE id=?", (first["id"],)).fetchone()[0] == raw
