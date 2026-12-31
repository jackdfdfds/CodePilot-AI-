"""Small, evidence-based compatibility checks within visible Python source windows."""

import ast
import json
import re
from collections import Counter, defaultdict
from itertools import pairwise
from textwrap import dedent

from .interfaces import _bindings, _body
from .iterator_checks import SLICE_CHECK, WINDOW_CHECK, iterator_checks
from .numeric_checks import NUMERIC_CHECK, numeric_checks
from .workspaces import MAX_CHARS, MAX_LINES

DATE_CHECK = (
    "日期基准自检。已读代码把时间转成日期，又使用本机的当前日期。"
    "若要按输入时区判断，先保留原始对象和时区，把输入日期和参照日放在同一时区，"
    "例如用带该时区的当前时间取日期。纯日期和无时区输入保持原行为。"
    "分别检查每个入口、远近分支和转发的实参。不要把已丢失时区的日期传给另一个会重新计算今天的函数。"
    "用两地跨日的同一时刻逐层推演。"
)
ZONE_CHECK = (
    "时区传递自检。逐个分支检查时间参数和参照时间，比较或相减前确认两侧的时区语义一致。"
    "区分保留本地日历值和保持同一时刻的转换。检查显式参数能否传到下游，省略参数时保留原行为。"
)
FLOW_CHECK = (
    "同文件调用自检。沿调用链检查各分支是否丢失原始信息，区分省略参数和显式传值。"
    "若新增规则只属于某一入口，优先在该入口处理，保留辅助函数单独调用和其他调用方原有的语义。"
)
FALLBACK_CHECK = (
    "原值返回自检。已读辅助函数在条件不满足时原样返回输入，这本身可能有独立测试或其他调用方依赖。"
    "如果只有业务入口需要新行为，保留辅助函数原样，在调用处区分返回值是否仍等于输入，"
    "只对需要的情形处理。分别检查命中、未命中和未提供输入时的行为。"
)
_HEADER = re.compile(r"^( {0,12})def [A-Za-z_]\w*\(")
_NAME = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]{0,39}")
_BOUNDARIES = {
    SLICE_CHECK: re.compile(r"切片|负步长|负步幅|::\s*-\d|slic(?:e[sd]?|ing)\b|negative\s+step", re.I),
    WINDOW_CHECK: re.compile(r"窗口|补齐|空输入|输入为空|window(?:ed|s|_size)?\b|empty\s+input", re.I),
    NUMERIC_CHECK: re.compile(
        r"非有限|无穷|无限大|(?<![a-z0-9_])(?:nan|inf(?:inity)?|non[- ]?finite)(?![a-z0-9_])", re.I
    ),
}


def _reads(messages, project):
    """Ignore omitted, rejected and clipped lines. Never consult files or cached full originals."""
    count = 0
    for message in reversed(messages):
        if message.get("role") != "tool":
            continue
        try:
            data = json.loads(message["content"])
        except (TypeError, KeyError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict) or data.get("status") != "done":
            continue
        path, start, text = (data.get(k) for k in ("file", "start_line", "result"))
        if not (
            isinstance(path, str)
            and path.endswith(".py")
            and path in project.seen
            and path not in project.excluded
            and type(start) is int
            and start > 0
            and isinstance(text, str)
            and "def " in text
        ):
            continue
        lines = text.split("\n")
        if len(lines) > MAX_LINES or data.get("end_line") != start + len(lines) - 1:
            continue
        if not all(
            i in project.seen[path] and line.startswith(f"L{i}|") for i, line in enumerate(lines, start)
        ):
            continue
        source = "\n".join(line.partition("|")[2] for line in lines)
        if len(source) <= MAX_CHARS:
            yield path, start, source
            count += 1
            if count == 8:
                return


def _functions(source):
    """Only inspect whole definitions, even when a read starts or ends in another function."""
    try:
        tree = ast.parse(dedent(source))
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        tree = None
    if tree:
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                yield node.lineno, node
            elif isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, ast.FunctionDef):
                        yield method.lineno, method
        return

    # A page can start inside a previous function. Parse disjoint blocks,
    # without inventing missing source at a gap or joining unrelated reads.
    lines = source.split("\n")
    starts = [i for i, line in enumerate(lines) if _HEADER.match(line)]
    for i, j in pairwise([*starts, len(lines)]):
        block = lines[i:j]
        while block and (not block[-1].strip() or block[-1].lstrip().startswith("@")):
            block.pop()
        try:
            # A multi-line string may contain an unindented line. Only the
            # definition header needs to move to column zero for a method.
            body = ast.parse("\n".join([block[0].lstrip(), *block[1:]])).body
        except (SyntaxError, ValueError, RecursionError, OverflowError):
            continue
        if len(body) == 1 and isinstance(body[0], ast.FunctionDef):
            yield i + 1, body[0]


def _name(value, name):
    return isinstance(value, ast.Name) and value.id == name


def _projects_date(call, params):
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "date":
        return False
    if not call.args:
        return isinstance(call.func.value, ast.Name) and call.func.value.id in params
    if len(call.args) != 3 or not all(isinstance(arg, ast.Attribute) for arg in call.args):
        return False
    return [arg.attr for arg in call.args] == ["year", "month", "day"] and any(
        all(_name(arg.value, name) for arg in call.args) for name in params
    )


def _local_today(call):
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "today"
        and isinstance(func.value, (ast.Name, ast.Attribute))
        and (func.value.id if isinstance(func.value, ast.Name) else func.value.attr) == "date"
        and not call.args
        and not call.keywords
    )


def _has_zone_clock(call):
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "now":
        return False
    zone = call.args[0] if call.args else next((kw.value for kw in call.keywords if kw.arg == "tz"), None)
    return zone is not None and not (isinstance(zone, ast.Constant) and zone.value is None)


def _returns_input(fn, params):
    """Recognize a guarded rewrite followed by a common return, not an arbitrary identity function."""
    if len(params) != 1 or len(fn.body) < 2:
        return False
    name = params[0]
    branch, last = fn.body[-2:]
    if not (
        isinstance(last, ast.Return)
        and _name(last.value, name)
        and isinstance(branch, ast.If)
        and not branch.orelse
        and isinstance(branch.test, ast.Name)
    ):
        return False
    # A prior change to the parameter, or an early exit, invalidates this inference.
    prefix = fn.body[:-2]
    if not all(isinstance(stmt, (ast.Assign, ast.Expr)) for stmt in prefix):
        return False
    if any(_name(n, name) and isinstance(n.ctx, ast.Store) for stmt in prefix for n in ast.walk(stmt)):
        return False
    return any(
        isinstance(stmt, ast.Assign) and any(_name(t, name) for t in stmt.targets) for stmt in branch.body
    )


def _callee(call, params, bound):
    if isinstance(call.func, ast.Name):
        name = call.func.id
        if name not in params and not bound[name]:
            return name
    if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
        if call.func.value.id in ("self", "cls") and params and params[0] in ("self", "cls"):
            return call.func.attr
    return None


def _needs_clock(calls):
    return any(
        (isinstance(c.func, ast.Attribute) and c.func.attr in ("now", "utcnow", "today"))
        or (isinstance(c.func, ast.Name) and c.func.id.strip("_") == "now")
        or any(kw.arg in ("tz", "tzinfo") for kw in c.keywords)
        for c in calls
    )


def _current_goal(messages):
    # The pinned task may include a parent's answer or a list of rejected actions.
    if len(messages) < 2 or messages[1].get("role") != "user":
        return ""
    text = messages[1].get("content")
    if not isinstance(text, str):
        return ""
    return text.partition("\n已拒绝的操作，")[0].rsplit("\n\n当前问题\n", 1)[-1]


def local_checks(messages, project, *, boundary_checks=True):
    """Give bounded advice. Never put expressions or arbitrary task text into the note."""
    functions = defaultdict(dict)
    for path, start, source in _reads(messages, project):
        for offset, fn in _functions(source):
            if _NAME.fullmatch(fn.name):
                functions[path][start + offset - 1] = fn

    goal = _current_goal(messages)
    mentioned = set(_NAME.findall(goal))
    zone_task = re.search(r"时区|time[ _-]?zone|tzinfo|utc offset", goal, re.I)
    # The same source window can include unrelated functions. Require both a
    # topic in the current goal and a matching data flow in a visible definition.
    pending = {note for note, topic in _BOUNDARIES.items() if boundary_checks and topic.search(goal)}
    boundaries = []
    clock = ""
    fallback, flow = [], []
    for definitions in functions.values():
        names = Counter(fn.name for fn in definitions.values())
        guarded, edges = set(), []
        for fn in definitions.values():
            params = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args)]
            nodes = list(_body(fn))
            if any(
                isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef, ast.Lambda))
                for n in nodes
            ):
                continue
            if SLICE_CHECK in pending or WINDOW_CHECK in pending:
                for note in iterator_checks(fn):
                    if note in pending:
                        boundaries.append(note)
                        pending.remove(note)
            if NUMERIC_CHECK in pending and numeric_checks(fn):
                boundaries.append(NUMERIC_CHECK)
                pending.remove(NUMERIC_CHECK)
            calls = [n for n in nodes if isinstance(n, ast.Call)]
            if (
                any(_local_today(c) for c in calls)
                and any(_projects_date(c, params) for c in calls)
                and not any(_has_zone_clock(c) for c in calls)
            ):
                clock = DATE_CHECK
            elif not clock and zone_task and _needs_clock(calls):
                clock = ZONE_CHECK
            if _returns_input(fn, params):
                guarded.add(fn.name)
            bound = _bindings(nodes, module_scope=False)
            for call in calls:
                target = _callee(call, params, bound)
                if target != fn.name and names[target] == names[fn.name] == 1:
                    edges.append((fn.name, target, len(call.args) == 1 and not call.keywords))
        for caller, helper, single in edges:
            if single and helper in guarded:
                fallback.append((caller, helper))
            elif caller in mentioned and (caller, helper) not in flow:
                flow.append((caller, helper))
    notes = [clock] if clock else []
    if fallback or flow:
        note = FALLBACK_CHECK if fallback else FLOW_CHECK
        notes.append(note + " 已读调用（仅作数据）" + json.dumps((fallback or flow)[:2]))
    return "\n".join([*notes, *boundaries])
