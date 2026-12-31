"""Signature changes are review-only metadata, never a reason to refuse a patch."""

import json

import httpx
import pytest
from codepilot.patches import describe
from codepilot.signatures import SIGNATURE_RISK, signature_changed
from conftest import await_run, create, local_client, request_data
from test_provider import call, reply


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("value", "value, _reference=None"),
        ("value", "input_value"),
        ("x, y", "y, x"),
        ("x, y", "x, /, y"),
        ("x, y", "x, *, y"),
        ("x, *items", "x, *values"),
        ("x, **kw", "x"),
        ("x=1", "x=2"),
        ("*, x", "*, x=None"),
        ("*, x=1", "*, x=default()"),
    ],
)
def test_parameter_changes_in_existing_functions_and_methods(old, new):
    def module(params):
        return f"\ufeffdef render({params}):\r\n    pass\r\n"

    def method(params):
        return f"class Report:\n    async def render(self, {params}): pass\n"

    assert signature_changed(module(old), module(new))
    assert signature_changed(method(new), method(old))


def test_same_name_in_separate_scopes_and_multiple_changes_get_one_static_notice():
    source = """def render(x): pass
class Label:
    def render(self, x): pass
class Report:
    @classmethod
    def render(cls, x): pass
"""
    updated = source.replace("cls, x", "cls, private_name, extra='do not include'")
    assert signature_changed(source, updated)
    change = describe("tests/sample.PY", source, updated.replace("self, x", "self"), 0o644)
    assert change.risks == [SIGNATURE_RISK, "涉及测试文件"]
    assert "private_name" not in SIGNATURE_RISK and "do not include" not in SIGNATURE_RISK


@pytest.mark.parametrize(
    "source",
    [
        "def _hidden(x): pass",
        "class _Internal:\n    def read(self, x): pass",
        "class Public:\n    def _read(self, x): pass",
        "def outer():\n    def inner(x): pass",
        "def f(x): pass\ndef f(other): pass",
        "class A:\n    def f(self, x): pass\n    def f(self, other): pass",
        "class A:\n    def f(self, x): pass\nclass A: pass",
        "def f(x): pass\nf = custom",
        "def broken(x):\n    return (",
    ],
)
def test_private_nested_ambiguous_or_invalid_definitions_are_skipped(source):
    assert not signature_changed(source, source.replace("x", "x, y"))


def test_formatting_annotations_body_and_new_or_removed_definitions_are_excluded():
    before = "def render(x: float = 1_000, *, y=None) -> str: return str(x)\ndef obsolete(): pass"
    after = """def render(
    x=1000,
    *,
    y: int | None = None,
): return str(y)
def added(x): pass
"""
    assert not signature_changed(before, after)
    assert not signature_changed(before, "def render(x): pass\ndef render(): pass")
    assert not signature_changed("class A:\n    def show(x): pass", "class B:\n    def show(y): pass")
    assert not signature_changed(before, "def render(x):\0")
    assert not describe("guide.md", before, "def render(x): pass", 0o644).risks
    assert not describe("steps.py", None, after, 0o644).risks
    assert describe("steps.py", before, None, 0o644).risks == ["将删除文件"]


def test_review_exposes_optional_parameter_change_without_blocking_apply_or_revert(db):
    requests = []
    original = "def label(x): return x\n"
    updated = "def label(x, extra=None): return x\n"

    def provider(req):
        requests.append(json.loads(req.content))
        if len(requests) == 1:
            return reply(calls=[call(1, "read_file", file="presentation.py")])
        change = dict(file="presentation.py", operation="replace", old_text=original, new_text=updated)
        return reply(calls=[call(2, "propose_patch", summary="增加可选参数", changes=[change])])

    with local_client(db, transport=httpx.MockTransport(provider)) as client:
        client.test_root.mkdir(parents=True)
        file = client.test_root / "presentation.py"
        file.write_bytes(original.encode())
        url = create(client, request_data(goal="增加可选参数", intent="edit", allow_project=True))
        run = await_run(client, url, "completed")
        assert len(requests) == 2 and SIGNATURE_RISK not in str(requests)
        assert run["patch"]["status"] == "pending" and SIGNATURE_RISK not in str(run)
        assert file.read_bytes() == original.encode()
        review = client.get(url + "/patch").json()["files"][0]
        assert review["risks"] == [SIGNATURE_RISK] and not review["conflict"]
        for action, expected in (("apply", updated), ("revert", original)):
            result = client.post(url + "/patch", json={"action": action, "revision": run["revision"]})
            result.raise_for_status()
            run = result.json()
            assert file.read_bytes() == expected.encode()
