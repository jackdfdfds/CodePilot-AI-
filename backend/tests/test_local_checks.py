"""Visibility boundaries and request-level tests for local Python compatibility checks."""

import json
from collections import defaultdict
from types import SimpleNamespace

import httpx
import pytest
from codepilot.agent import INTERFACE_HINT
from codepilot.local_checks import DATE_CHECK, FALLBACK_CHECK, FLOW_CHECK, ZONE_CHECK, local_checks
from codepilot.patches import EditProject
from codepilot.tools import tool_result
from conftest import await_run, create, local_client, request_data
from test_provider import KEY, call, reply

CLOCK = """def label(stamp):
    plain = calendar.date(stamp.year, stamp.month, stamp.day)
    return (plain - calendar.date.today()).days"""
NORMALIZE = """    @staticmethod
    def adjust(value):
        found = lookup(value)
        if found:
            value = found.result
        return value"""
WRAPPER = '''    def present(self, token):
        """Samples
no leading indentation
        """
        cls = type(self)
        return cls.adjust(token)
    def next_method(
'''


def window(source, start=20, path="impl.py"):
    lines = source.splitlines()
    data = dict(
        status="done",
        file=path,
        start_line=start,
        end_line=start + len(lines) - 1,
        result="\n".join(f"L{i}|{line}" for i, line in enumerate(lines, start)),
    )
    return dict(role="tool", content=json.dumps(data))


def inspect(*windows, goal="", exclude=False, clip=False):
    project = SimpleNamespace(seen=defaultdict(set), excluded=set())
    for page in windows:
        data = json.loads(page["content"])
        path = data["file"]
        project.seen[path].update(range(data["start_line"], data["end_line"] + 1 - int(clip)))
        if exclude:
            project.excluded.add(path)
    return local_checks([dict(role="system"), dict(role="user", content=goal), *windows], project)


def test_date_projection_in_authorized_interior_window(tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    source = "private_code = 'unread'\n" * 19 + CLOCK + "\n# not sent\n"
    path = root / "impl.py"
    path.write_text(source, "utf8")
    project = EditProject(root, "files", KEY)
    op = project.plan("read_file", dict(file="impl.py", start_line=20, end_line=22))
    op.result = project.observe(op)
    op.status = "done"
    message = dict(role="tool", content=tool_result(op))
    assert "private_code" not in message["content"]
    path.write_text("raise AssertionError('must not read again')", "utf8")
    assert local_checks([message], project) == DATE_CHECK
    assert not local_checks([], project)
    assert not local_checks([{**message, "role": "assistant"}], project)
    project.seen["impl.py"].discard(21)
    assert not local_checks([message], project)
    project.seen["impl.py"].add(21)
    project.exclude("impl.py")
    assert not local_checks([message], project)


@pytest.mark.parametrize(
    "change",
    [
        {"status": "rejected"},
        {"status": "failed"},
        {"start_line": True},
        {"end_line": 123},
        {"file": "impl.js"},
        {"start_line": 19},
        {"result": "L20|" + CLOCK},
    ],
)
def test_malformed_or_unapproved_results_never_contribute(change):
    msg = window(CLOCK)
    data = json.loads(msg["content"])
    msg["content"] = json.dumps({**data, **change})
    project = SimpleNamespace(
        seen={"impl.py": set(range(1, 130)), "impl.js": set(range(1, 130))}, excluded=set()
    )
    assert not local_checks([msg], project)


def test_zone_hint_requires_current_intent_and_observed_clock():
    page = window("def distance(value):\n    return clock.now() - value")
    assert inspect(page, goal="time zone handling") == ZONE_CHECK
    assert not inspect(page, goal="比较数字")
    assert not inspect(page, goal="上一轮问答\n时区\n\n当前问题\n其他话题")
    assert not inspect(page, goal="比较数字\n已拒绝的操作，不得再次申请。时区")
    assert not inspect(window("def render():\n    return 'clock.now()'"), goal="时区")
    assert not inspect(page, goal="时区", clip=True)
    assert not inspect(page, goal="时区", exclude=True)


def test_calendar_clock_already_uses_explicit_zone_or_different_source():
    for code in [
        CLOCK.replace(
            "    plain",
            "    if stamp.tzinfo:\n        return dt.datetime.now(tz=stamp.tzinfo).date()\n    plain",
        ),
        CLOCK.replace("stamp.day", "other.day"),
        CLOCK.replace("calendar.date.today()", "settings.today()"),
        'doc = """' + CLOCK + '"""',
        CLOCK.replace("return", "def unfinished("),
    ]:
        assert DATE_CHECK not in inspect(window(code))
    assert DATE_CHECK in inspect(window("def delta(x):\n    return x.date() - date.today()"))


def test_return_unchanged_across_disjoint_windows_with_partial_methods():
    a, b = window(NORMALIZE), window(WRAPPER, 300)
    for pair in ((a, b), (b, a), (a, a, b)):
        note = inspect(*pair)
        assert note.startswith(FALLBACK_CHECK)
        assert '["present", "adjust"]' in note and len(note) < 250
        assert "no leading" not in note and "lookup" not in note
    assert not inspect(a)
    assert not inspect(b)
    assert not inspect(a, b, clip=True)
    assert not inspect(a, b, exclude=True)
    assert not inspect(a, window(WRAPPER, 300, "other.py"))
    assert not inspect(a, b, window(NORMALIZE, 600))
    assert not inspect(window(NORMALIZE.replace("return value", "return value.upper()")), b)
    assert not inspect(window(NORMALIZE.replace("found =", "value = str(value)\n        found =")), b)
    assert not inspect(
        window(NORMALIZE.replace("return value", "else:\n            value = 0\n        return value")), b
    )


def test_only_visible_and_unshadowed_named_edges_are_reported():
    functions = "def dispatch(x):\n    return adapt(x)\n\ndef adapt(v):\n    return str(v)\n"
    assert FLOW_CHECK in inspect(window(functions), goal="fix dispatch()")
    assert not inspect(window(functions), goal="fix dispatch_other()")
    assert not inspect(window(functions.replace("dispatch(x)", "dispatch(x,adapt)")), goal="fix dispatch")
    assert not inspect(
        window(functions.replace("    return adapt", "    adapt = load()\n    return adapt")),
        goal="fix dispatch",
    )
    assert not inspect(
        window(functions.replace("    return adapt(x)", "    def nested(): return adapt(x)")),
        goal="fix dispatch",
    )
    assert not inspect(
        window(functions), *(window("def f(): pass", 1000 * n) for n in range(1, 9)), goal="fix dispatch"
    )


@pytest.mark.parametrize("intent", ["ask", "auto", "edit"])
def test_advice_reaches_only_edit_capable_requests_after_read(db, intent):
    sent = []

    def send(req):
        sent.append(json.loads(req.content))
        if len(sent) > 1:
            return reply("已检查日期计算。")
        return reply(
            calls=[
                call(1, "read_file", file="impl.py", start_line=20, end_line=22),
                call(2, "read_file", file="sample.py"),
            ]
        )

    with local_client(db, transport=httpx.MockTransport(send)) as client:
        client.test_root.mkdir(parents=True, exist_ok=True)
        (client.test_root / "impl.py").write_text("# hidden\n" * 19 + CLOCK, "utf8")
        (client.test_root / "sample.py").write_text("count = 0\n", "utf8")
        path = create(
            client, request_data(goal="检查日期计算", intent=intent, allow_project=True, max_calls=3)
        )
        run = await_run(client, path, "completed")
    assert len(sent) == 2 and not run["patch"]
    assert DATE_CHECK not in str(sent[0])
    assert (DATE_CHECK in str(sent[1])) is (intent != "ask")
    assert INTERFACE_HINT not in str(sent[1]) and "# hidden" not in str(sent)
