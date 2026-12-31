"""Static advice for two iterator boundary patterns within one visible function."""

import ast
from collections import defaultdict

from .interfaces import _bindings, _body

SLICE_CHECK = (
    "切片惰性自检。负步长时区分省略终点和显式负终点。只换默认值仍可能触发负数分支，耗尽底层输入。"
    "起点非负且省略终点时只需缓存到起点（含），扣除已有缓存。保留依赖尾部的分支，"
    "核对实际读取次数、切片结果和后续迭代位置。"
)
WINDOW_CHECK = (
    "窗口补齐自检。追加占位后再判空可能漏掉原始空输入。若短窗口还会自动补齐，"
    "核对两处填充和过滤是否使用同一专用标记。若预读判空，应在原始输入上做并保留首项。"
    "分别推演空输入、真实的 None 和不足一窗的输入，核对谓词调用与输出。"
)


def _itertools(func, name, local):
    match func:
        case ast.Name(id=op):
            return op == name and op not in local
        case ast.Attribute(value=ast.Name(id="itertools"), attr=op):
            return op == name and "itertools" not in local
    return False


def _padded_window(fn, params, bindings, local):
    # Follow a single assignment of an input padded by width - 1 into a
    # two-argument consumer of that same width. Never quote the fill value.
    padded, pending = {}, set()
    for stmt in fn.body:
        # If the consumer is later replaced, only the version actually used
        # matters. Peeking at the already padded stream counts as a use.
        if pending and any(
            isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in pending
            for n in ast.walk(stmt)
        ):
            return True
        match stmt:
            case ast.Assign(targets=[ast.Name(id=target)], value=call):
                pending.discard(target)
            case _:
                continue
        if not isinstance(call, ast.Call) or call.keywords or len(call.args) != 2:
            continue
        source, tail = call.args
        if not isinstance(source, ast.Name):
            continue
        if isinstance(tail, ast.Name) and padded.get(source.id) == tail.id:
            pending.add(target)
            continue
        if (
            source.id not in params
            or bindings[source.id]
            or bindings[target] != 1
            or not _itertools(call.func, "chain", local)
        ):
            continue
        match tail:
            case ast.Call(
                func=op,
                args=[_, ast.BinOp(left=ast.Name(id=width), op=ast.Sub(), right=ast.Constant(value=1))],
                keywords=[],
            ) if width in params and not bindings[width] and _itertools(op, "repeat", local):
                padded[target] = width
    return False


def _ref(expr):
    match expr:
        case ast.Name(id=name):
            return ("", name)
        case ast.Attribute(value=ast.Name(id=root), attr=attr):
            return (root, attr)
    return None


def _extensions(statements, *, limited, local):
    for stmt in statements:
        # An unconditional read is the risk. The bounded branch may first
        # check whether there are enough elements in the cache.
        for node in ast.walk(stmt) if limited else (stmt,):
            match node:
                case ast.Expr(
                    value=ast.Call(
                        func=ast.Attribute(value=buffer, attr="extend"), args=[source], keywords=[]
                    )
                ):
                    if limited:
                        if not (
                            isinstance(source, ast.Call)
                            and len(source.args) == 2
                            and _itertools(source.func, "islice", local)
                        ):
                            continue
                        source = source.args[0]
                    if (dst := _ref(buffer)) and (src := _ref(source)) and dst != src:
                        yield dst, src


def _slice_cache(fn, nodes, params, bindings, local):
    fields = defaultdict(set)
    stops = defaultdict(list)
    for node in nodes:
        match node:
            case ast.Attribute(value=ast.Name(id=key), attr=field) if key in params:
                fields[key].add(field)
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.IfExp(test=test, orelse=value)):
                match test:
                    case ast.Compare(
                        left=ast.Attribute(value=ast.Name(id=key), attr="stop"),
                        ops=[ast.Is()],
                        comparators=[ast.Constant(value=None)],
                    ) if _ref(value) == (key, "stop"):
                        stops[name].append((key, node.lineno))

    # Both step directions may assign the same local. Reject an unrelated
    # rebinding, a different slice object, or normalization after the guard.
    normalized = {}
    for name, origins in stops.items():
        key = origins[0][0]
        if (
            len(origins) == bindings[name]
            and all(owner == key for owner, _ in origins)
            and {"start", "step"} <= fields[key]
            and not bindings[key]
        ):
            normalized[name] = max(line for _, line in origins)

    # An omitted stop has already been normalized. A bare negative test can
    # now take the full-consumption branch even for a bounded reverse slice.
    for stmt in fn.body:
        if not isinstance(stmt, ast.If) or not stmt.orelse:
            continue
        test = stmt.test
        terms = test.values if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or) else [test]
        for term in terms:
            match term:
                case ast.Compare(left=ast.Name(id=name), ops=[ast.Lt()], comparators=[ast.Constant(value=0)]):
                    if name not in normalized or normalized[name] >= stmt.lineno:
                        continue
                    whole = set(_extensions(stmt.body, limited=False, local=local))
                    if whole and not whole.isdisjoint(_extensions(stmt.orelse, limited=True, local=local)):
                        return True
    return False


def iterator_checks(fn: ast.FunctionDef) -> list[str]:
    """Return only static notes for a single function, without consulting files or task text."""
    nodes = list(_body(fn))
    if any(isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef, ast.Lambda)) for n in nodes):
        return []
    args = fn.args
    params = {a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg) if a}
    bindings = _bindings(nodes, module_scope=False)
    local = params | set(bindings) | {fn.name}
    notes = []
    if _slice_cache(fn, nodes, params, bindings, local):
        notes.append(SLICE_CHECK)
    if _padded_window(fn, params, bindings, local):
        notes.append(WINDOW_CHECK)
    return notes
