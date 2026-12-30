"""A single local composer, with the same approval and review boundaries as before."""

import json

import httpx
import pytest
from codepilot.providers import AUTO_SYSTEM, SYSTEM
from conftest import FILES, await_run, create, local_client, request_data
from test_context import expensive
from test_patches import FIXED, ORIGINAL, SOURCE, decision, prepare, submit
from test_provider import call, reply


def test_unified_question_uses_one_request_and_retries_are_idempotent(db):
    sent = []

    def provider(request):
        sent.append(json.loads(request.content))
        return reply("先解释原因。")

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        assert client.get("/api/bootstrap").json()["unified_tasks"] is True
        data = request_data(intent="auto", goal="怎么改更合适？先不要修改。")
        url = create(client, data)
        result = await_run(client, url, "completed")
        assert result["intent"] == "auto" and result["exit_status"] == "Answered"
        assert result["answer"] == "先解释原因。" and result["patch"] is None
        assert client.get(url + "/patch").status_code == 404
        assert create(client, data) == url
        assert client.post("/api/runs", json={**data, "intent": "edit"}).status_code == 409
        assert len(result["rounds"]) == len(sent) == 1
        assert sent[0]["messages"][0]["content"] == AUTO_SYSTEM
        assert sent[0]["messages"][1]["content"] == data["goal"]
        assert {tool["function"]["name"] for tool in sent[0]["tools"]} == {
            "list_files",
            "search_code",
            "read_file",
            "propose_patch",
        }


@pytest.mark.parametrize("prior_intent", ["auto", "edit"])
def test_follow_up_question_does_not_apply_or_replace_previous_proposal(db, prior_intent):
    with local_client(db) as client:
        root = prepare(client)
        path, old = submit(client, multiple=False, intent=prior_intent)
        assert old["patch"]["status"] == "pending"
        goal = "为什么要加一？先不要再修改。"
        url = create(client, request_data(goal=goal, intent="auto", parent_id=old["id"]))
        answer = await_run(client, url, "completed")
        assert "上界不包含" in answer["answer"] and answer["patch"] is None
        assert not answer["allow_project"] and not answer["read_grant_id"]
        assert (root / SOURCE).read_bytes() == ORIGINAL.encode()

    with local_client(db, key="") as client:
        assert client.get(path + "/patch").json()["files"][0]["after"] == FIXED
        applied = decision(client, path, old, "apply").json()
        assert (root / SOURCE).read_bytes() == FIXED.encode()
        assert decision(client, path, applied, "revert").json()["patch"]["status"] == "reverted"
        assert (root / SOURCE).read_bytes() == ORIGINAL.encode()


@pytest.mark.parametrize("complete", [True, False])
def test_compaction_reserves_the_last_lookup_only_if_selected_source_is_incomplete(db, complete):
    sent = []
    responses = [
        reply(calls=[call(1, "list_files")]),
        expensive(call(2, "read_file", file=FILES[0], start_line=1, end_line=2 if complete else 1)),
        reply("已读完。") if complete else reply(calls=[call(3, "read_file", file=FILES[0], start_line=2)]),
        reply("包含右端点。"),
    ]

    def provider(request):
        sent.append(json.loads(request.content))
        return responses.pop(0)

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        data = request_data(
            goal="包含右端点吗？", intent="auto", max_calls=4, selected_files=[FILES[0]], allow_selected=True
        )
        run = await_run(client, create(client, data), "completed")
        assert len(sent) == len(run["rounds"]) == 4
        assert run["answer"] == "包含右端点。" and not run["patch"]
        assert ("tools" not in sent[2]) is complete
        assert run["rounds"][2]["kind"] == ("summary" if complete else "analysis")


def test_final_request_allows_an_answer_after_lookups_without_requiring_a_patch(db):
    sent = []
    responses = [
        reply(calls=[call(1, "list_files")]),
        reply(calls=[call(2, "read_file", file=FILES[0])]),
        reply("包含右端点。"),
    ]

    def provider(request):
        sent.append(json.loads(request.content))
        return responses.pop(0)

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        data = request_data(goal="包含右端点吗？", intent="auto", max_calls=3, allow_project=True)
        result = await_run(client, create(client, data), "completed")
        assert result["answer"] == "包含右端点。" and not result["patch"]
        assert len(sent) == len(result["rounds"]) == 3
        assert "只有明确要求实际改动" in sent[1]["messages"][-1]["content"]
        assert [tool["function"]["name"] for tool in sent[2]["tools"]] == ["propose_patch"]
        assert "回答当前问题" in sent[2]["messages"][-1]["content"]
        assert "请用 propose_patch 提交" not in str(sent)
        assert "仅根据已读原文提交" not in str(sent)


@pytest.mark.parametrize("snapshot", [True, False])
def test_snapshot_and_unspecified_api_intent_are_read_only_even_if_model_attempts_a_patch(db, snapshot):
    sent = []

    def provider(request):
        sent.append(json.loads(request.content))
        return reply(
            calls=[
                call(
                    1,
                    "propose_patch",
                    summary="新增文件",
                    changes=[{"operation": "add", "file": "extra.py", "new_text": "pass"}],
                )
            ]
        )

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        root = prepare(client)
        data = request_data(goal="直接添加文件")
        if snapshot:
            space = client.app.state.store.register(root, source="https://github.com/sample/project")
            data.update(workspace_id=space.id, intent="auto")
        path = create(client, data)
        result = await_run(client, path, "failed")
        assert result["intent"] == "ask" and result["patch"] is None
        assert "工具调用范围" in result["error"] and not (root / "extra.py").exists()
        assert create(client, data) == path and len(sent) == 1
        assert sent[0]["messages"][0]["content"] == SYSTEM
        assert "propose_patch" not in str(sent[0]["tools"])
