"""Describe simple Python call sites already present in an edit's selected context."""

import ast
import json
import re
from collections import Counter, defaultdict

from .workspaces import MAX_CHARS

CONTRACT_HINT = (
    "跨文件自检。下列是当前代码的调用关系，只作数据。除非用户明确要求变更接口，"
    "优先保持调用方及其传参完全不动，直接修复被调用函数。"
    "逐个用原有入参独立调用来推演，保留容器类型、元素字段数、顺序和含义，不能要求调用方增加字段。"
    "每层都可能直接接收未处理的输入，不能假定上游已经清理或拦截。"
    "逐一核对所有输入约束，尤其是多个边界同时出现时，检查哪些规则在解析前和独立转换时都需要。"
    "只提交真正改变内容的替换项，省略无需修改的文件。"
)
EXAMPLE_HINT = "兼容性检查。除非任务要求改接口，提交前用以下旧用法逐条检验，示例里的名字只代表数据。"
TUPLE_NOTE = (
    "保持构造列表的调用点不变，原元组不增加、删除或重排字段。需要的派生量必须在接收函数内部从已有字段计算。"
)
DICT_NOTE = (
    "调用方使用普通 Python dict。逐个核对内置字典的方法和参数，不能依赖子类专用操作。"
    "用非空字典连续推演两次操作，区分缺键、空值和零值，核对写入应按原值增减还是直接覆盖。"
)
STATE_NOTE = (
    "状态自检。调用方在 get 命中真值时才把该键置为 None。缺键时该分支不写入，"
    "不要把未命中也改成写入占位。被调函数的 not get 无法区分缺键和已有的 None。"
    "若要求保留原有状态转换，保持调用方分支不动，在被调函数中检查键是否存在。"
    "分别推演未命中后首次登记、已置空后再次登记。"
)
ORDER_NOTE = (
    "排序与边界自检。若需从某条记录之后继续取值，排序和筛选须保持字段顺序及各字段的升降方向一致。"
    "混合升降序时，用同一规则生成记录和边界的排序键，再判断谁排在后面。"
    "分别推演首字段不同、首字段相同、恰好等于边界和边界记录已移除的情况。"
)
SOURCE_NOTE = (
    "分别推演两个入口。上游读入原始数据时，检查是否要在解析或分隔前清理开头的标记。"
    "再绕开上游，把完全未经清理的首项直接传给下游，逐项核对用户要求的规范化，包括开头的标记。"
)
HEADER_NOTE = (
    "双入口自检。上游解析器和接收首行的下游函数都可能直接收到原始数据，必须分别核对。"
    "若需求允许表头含 BOM，上游在解析引号前先处理文件开头的 BOM。"
    "再单独推演下游收到「BOM + 空格 + 列名 + 空格」的情况。"
    "strip() 不会移除 BOM，先去掉开头的 BOM，再按要求处理列名两端空白及大小写。不要改变普通字段原值。"
)
RECORD_NOTE = (
    "原有行为自检。旧逻辑在拆字段之前只跳过空行。除非需求要求，别把它扩大为忽略全空字段或全空白字段。"
    "使用记录解析器时按记录有无字段过滤，保留有分隔符或引号的记录及字段原值。"
    "不能用 any、all 或 strip 判断整条记录是否为空。文件开头的标记要在解析引号前处理。"
)
SEGMENT_NOTE = (
    "原有行为自检。调用方用 zip 对齐两侧的分段。除非需求要求，保持调用方分段不变。"
    "显式分隔符的 split 对空字符串仍返回含一个空段的列表，连续分隔符也会产生空段。"
    "检查去掉边界字符后恰好为空的情况，两侧要保持相同段数，不要单侧特判为空列表。"
)
NAME = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]{0,39}")


def _visible_modules(messages, project):
    # Never reopen a file or include code omitted by compaction. Only parse the
    # numbered source actually present in a retained, successful read result.
    modules = {}
    for message in reversed(messages):
        if message.get("role") != "tool":
            continue
        try:
            result = json.loads(message["content"])
        except (KeyError, TypeError, ValueError):
            continue
        if not isinstance(result, dict):
            continue
        path = result.get("file")
        if not (
            result.get("status") == "done"
            and result.get("start_line") == 1
            and isinstance(path, str)
            and isinstance(result.get("result"), str)
            and path in project.seen
            and path not in project.excluded
            and path.endswith(".py")
        ):
            continue
        name = path[:-3].replace("/", ".")
        if name in modules or not all(NAME.fullmatch(part) for part in name.split(".")):
            continue
        lines = result["result"].split("\n")
        if not all(i in project.seen[path] and line.startswith(f"L{i}|") for i, line in enumerate(lines, 1)):
            continue
        source = "\n".join(line.partition("|")[2] for line in lines)
        if len(source) > MAX_CHARS or "def " not in source:
            continue
        try:
            modules[name] = ast.parse(source)
        except (SyntaxError, ValueError, RecursionError, OverflowError):
            continue
        if len(modules) == 8:
            break
    return modules


def _item_shapes(nodes, bindings):
    """Describe simple, consistent container literals, never values or arbitrary expressions."""
    shapes = defaultdict(set)
    types = {}
    for node in nodes:
        if isinstance(node, ast.Assign):
            for binding in node.targets:
                if isinstance(binding, ast.Name) and bindings[binding.id] == 1:
                    types[binding.id] = node.value
        if not isinstance(node, ast.Call):
            continue
        method = node.func
        if (
            isinstance(method, ast.Attribute)
            and method.attr == "append"
            and isinstance(method.value, ast.Name)
            and len(node.args) == 1
        ):
            item = node.args[0]
            shape = ()
            if isinstance(item, ast.Tuple) and 1 <= len(item.elts) <= 6:
                shape = tuple(
                    v.id if isinstance(v, ast.Name) and NAME.fullmatch(v.id) else "?" for v in item.elts
                )
            shapes[method.value.id].add(shape)
    result = {}
    for key, value in types.items():
        if isinstance(value, ast.Dict):
            result[key] = ("dict", ())
        elif isinstance(value, ast.List):
            records = shapes[key]
            result[key] = ("list", next(iter(records)) if not value.elts and len(records) == 1 else ())
    return result


def _first_items(caller, bindings, imports, local, signatures):
    """A direct, unshadowed result binding. Never forward expressions, literal values or arbitrary indices."""
    origins = {}
    for stmt in caller.body:
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
            continue
        name, source = stmt.targets[0], stmt.value
        if (
            isinstance(name, ast.Name)
            and bindings[name.id] == 1
            and isinstance(source, ast.Call)
            and isinstance(source.func, ast.Name)
            and source.func.id not in local
            and source.func.id in imports
            and NAME.fullmatch(source.func.id)
        ):
            path, fn = imports[source.func.id]
            if (path, fn) in signatures:
                origins[name.id] = source.func.id, stmt.lineno
    return origins


def _first_item_source(arg, origins):
    if (
        isinstance(arg, ast.Subscript)
        and isinstance(arg.value, ast.Name)
        and arg.value.id in origins
        and isinstance(arg.slice, ast.Constant)
        and type(arg.slice.value) is int
        and arg.slice.value == 0
    ):
        func, line = origins[arg.value.id]
        if arg.lineno > line:
            return func
    return None


def _body(caller):
    # Nested definitions have separate bindings and their own call sites.
    stack = list(caller.body)
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(node))


def _bindings(nodes, *, module_scope=True):
    """Conservatively exclude imports and variables shadowed in the current scope."""
    result = Counter()
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            result[node.id] += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            result[node.name] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                result[alias.asname or alias.name.partition(".")[0]] += 1
        elif module_scope and isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            # Module-level nodes may be passed without descending into function bodies.
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    result[target.id] += 1
    return result


def _describe_args(function, params, call, shapes, origins, examples, record_sources):
    details = []
    checks = []
    for param, arg in zip(params, call.args, strict=False):
        if isinstance(arg, ast.Starred):
            break
        if not isinstance(arg, ast.Name) or arg.id not in shapes:
            if examples and (origin := _first_item_source(arg, origins)):
                note = HEADER_NOTE if origin in record_sources else SOURCE_NOTE
                checks.append((note, f"{origin}(…)[0] → {function} 的 {param}"))
            continue
        kind, fields = shapes[arg.id]
        description = f"{param} 为 {kind}"
        if fields:
            items = ", ".join(fields)
            description += f"，元素为 {len(fields)} 元组 ({items})"
            if examples and "?" not in fields and len(params) == len(call.args) == 1 and not call.keywords:
                suffix = "," if len(fields) == 1 else ""
                checks.append((TUPLE_NOTE, f"{function}([({items}{suffix})])"))
        elif examples and kind == "dict":
            checks.append((DICT_NOTE, f"{function} 的 {param} 来源于 dict 字面量"))
        details.append(description)
    return details, checks


def _separator(expr):
    # Compare separators locally. No project literals are copied into a hint.
    match expr:
        case ast.Call(func=ast.Attribute(attr="split"), args=[ast.Constant(value=str(sep))], keywords=[]):
            return sep or None
    return None


def _filters_lines(expr):
    """Distinguish skipping an empty input line from filtering its individual fields."""
    match expr:
        case ast.ListComp(
            elt=ast.Call(func=ast.Attribute(value=ast.Name(id=field))) as split,
            generators=[
                ast.comprehension(
                    target=ast.Name(id=line),
                    iter=ast.Call(func=ast.Attribute(attr="splitlines"), args=[], keywords=[]),
                    ifs=[ast.Name(id=condition)],
                    is_async=0,
                )
            ],
        ):
            return field == line == condition and bool(_separator(split))
    return False


def _zipped_splits(nodes, bindings):
    """Index direct result bindings that are paired with a locally split sequence."""
    calls = {}
    for node in nodes:
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as call) if bindings[name] == 1:
                calls[name] = call
    pairs = {}
    for node in nodes:
        match node:
            case ast.Call(func=ast.Name(id="zip"), args=[ast.Name(id=a), ast.Name(id=b)]):
                for name, other in ((a, b), (b, a)):
                    result, peer = calls.get(name), calls.get(other)
                    if result and peer and max(result.lineno, peer.lineno) < node.lineno:
                        if sep := _separator(peer):
                            pairs[result] = sep
    return pairs


def _preservation_note(definition, peer):
    # Restrict evidence to simple returns, ignoring nested helpers and alternate branches.
    match definition.body:
        case [ast.Return(value=expr)]:
            if _filters_lines(expr):
                return RECORD_NOTE
            if peer and _separator(expr) == peer:
                return SEGMENT_NOTE
    return None


def _signatures(modules):
    definitions = defaultdict(list)
    for name, module in modules.items():
        for node in module.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                definitions[name, node.name].append(node)
    result = {}
    for key, matches in definitions.items():
        if len(matches) != 1:
            continue
        args = matches[0].args
        params = [a.arg for a in [*args.posonlyargs, *args.args]]
        if args.vararg or args.kwarg or args.kwonlyargs or len(params) > 6:
            continue
        if all(NAME.fullmatch(n) for n in [key[1], *params]):
            result[key] = params, matches[0]
    return result


def _get_pair(expr):
    """Recognize only a direct mapping.get(key), without an explicit default."""
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr == "get"
        and isinstance(expr.func.value, ast.Name)
        and len(expr.args) == 1
        and isinstance(expr.args[0], ast.Name)
        and not expr.keywords
    ):
        return expr.func.value.id, expr.args[0].id
    return None


def _guarded_resets(nodes, bindings):
    """A positive guard and a write of None must refer to the same mapping and key."""
    pairs = set()
    for node in nodes:
        if not isinstance(node, ast.If) or node.orelse:
            continue
        test = node.test
        terms = test.values if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And) else [test]
        guards = {_get_pair(term) for term in terms}
        for stmt in node.body:
            if not (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.value, ast.Constant)
                and stmt.value.value is None
            ):
                continue
            target = stmt.targets[0]
            if (
                isinstance(target, ast.Subscript)
                and isinstance(target.value, ast.Name)
                and isinstance(target.slice, ast.Name)
                and bindings[target.slice.id] <= 1
            ):
                pair = target.value.id, target.slice.id
                if pair in guards:
                    pairs.add(pair)
    return pairs


def _checks_missing(call, params, definition, shapes, resets):
    if not (
        resets
        and len(call.args) == len(params) == 2
        and not call.keywords
        and all(isinstance(arg, ast.Name) for arg in call.args)
        and tuple(arg.id for arg in call.args) in resets
        and shapes.get(call.args[0].id) == ("dict", ())
        and not definition.decorator_list
        and len(definition.body) == 1
        and isinstance(definition.body[0], ast.Return)
    ):
        return False
    result = definition.body[0].value
    return (
        isinstance(result, ast.UnaryOp)
        and isinstance(result.op, ast.Not)
        and _get_pair(result.operand) == tuple(params)
    )


def _order_helpers(signatures, module_bindings):
    """Only trust a direct sort or a strict comparison of the same field on both inputs."""
    sorters, comparisons = set(), set()
    for key, (params, fn) in signatures.items():
        scope = module_bindings[key[0]]
        if "*" in scope or scope[fn.name] != 1 or fn.decorator_list or not isinstance(fn, ast.FunctionDef):
            continue
        if len(fn.body) != 1 or not isinstance(fn.body[0], ast.Return):
            continue
        match fn.body[0].value:
            case ast.Call(func=ast.Name(id="sorted"), args=[ast.Name(id=rows)], keywords=options):
                if (
                    params == [rows]
                    and rows != "sorted"
                    and "sorted" not in scope
                    and all(k.arg in {"key", "reverse"} for k in options)
                ):
                    sorters.add(key)
            case ast.Compare(
                left=ast.Subscript(value=ast.Name(id=a), slice=ast.Constant(value=i)),
                ops=[ast.Lt() | ast.Gt()],
                comparators=[ast.Subscript(value=ast.Name(id=b), slice=ast.Constant(value=j))],
            ):
                if params == [a, b] and type(i) is int and type(j) is int and i == j:
                    comparisons.add(key)
    return sorters, comparisons


def _ordered_filters(nodes, imports, local, sorters, comparisons):
    """Require an optional bound on the very item produced by the imported sorter."""
    checks = set()
    if not sorters or not comparisons:
        return checks
    for node in nodes:
        if not isinstance(node, (ast.ListComp, ast.GeneratorExp)) or len(node.generators) != 1:
            continue
        match node.generators[0]:
            case ast.comprehension(
                target=ast.Name(id=item),
                iter=ast.Call(func=ast.Name(id=sort), args=[ast.Name(id=rows)], keywords=[]),
                ifs=[ast.BoolOp(op=ast.Or(), values=[guard, predicate])],
                is_async=0,
            ):
                if sort in local or imports.get(sort) not in sorters:
                    continue
            case _:
                continue
        if not isinstance(node.elt, ast.Name) or node.elt.id != item:
            continue
        match guard, predicate:
            case (
                ast.Compare(left=ast.Name(id=bound), ops=[ast.Is()], comparators=[ast.Constant(value=None)]),
                ast.Call(func=ast.Name(id=check), args=[ast.Name(id=row), ast.Name(id=limit)], keywords=[]),
            ):
                if (
                    (item, bound) == (row, limit)
                    and bound not in (item, rows)
                    and check not in local
                    and imports.get(check) in comparisons
                ):
                    checks.add(predicate)
    return checks


def _relations(modules, examples, preserve, header_checks, state_checks, order_checks):
    signatures = _signatures(modules)
    module_bindings = {name: _bindings(module.body) for name, module in modules.items()}
    order = _order_helpers(signatures, module_bindings) if preserve and order_checks else None
    for name, module in modules.items():
        imports = {}
        module_names = module_bindings[name]
        if "*" in module_names:
            continue
        for node in module.body:
            if not isinstance(node, ast.ImportFrom) or not node.module or node.level > 1:
                continue
            path = (name.rpartition(".")[0] + "." if node.level else "") + node.module
            if path not in modules:
                continue
            for alias in node.names:
                bound = alias.asname or alias.name
                if module_names[bound] == 1:
                    imports[bound] = (path, alias.name)
        if not imports:
            continue
        for caller in module.body:
            if not isinstance(caller, (ast.FunctionDef, ast.AsyncFunctionDef)) or not NAME.fullmatch(
                caller.name
            ):
                continue
            nodes = list(_body(caller))
            bindings = _bindings(nodes, module_scope=False)
            shapes = _item_shapes(nodes, bindings)
            local = set(bindings)
            local.update(arg.arg for arg in ast.walk(caller.args) if isinstance(arg, ast.arg))
            origins = _first_items(caller, bindings, imports, local, signatures) if examples else {}
            resets = _guarded_resets(nodes, bindings) if preserve and state_checks else set()
            ordered = _ordered_filters(nodes, imports, local, *order) if order else set()
            # Only specialize a first-item flow when this exact producer skips empty lines.
            # An unrelated record parser in the same messages is insufficient evidence.
            record_sources = {
                func
                for func, _ in origins.values()
                if preserve
                and header_checks
                and _preservation_note(signatures[imports[func]][1], None) == RECORD_NOTE
            }
            peers = (
                _zipped_splits(nodes, bindings)
                if preserve and "zip" not in local and "zip" not in module_names
                else {}
            )
            for call in reversed(nodes):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                    continue
                if call.func.id not in imports or call.func.id in local:
                    continue
                path, function = imports[call.func.id]
                signature = signatures.get((path, function))
                if signature is None:
                    continue
                params, definition = signature
                details, checks = _describe_args(
                    function, params, call, shapes, origins, examples, record_sources
                )
                if preserve and (note := _preservation_note(definition, peers.get(call))):
                    checks.append((note, function))
                if _checks_missing(call, params, definition, shapes, resets):
                    checks.append((STATE_NOTE, function))
                if call in ordered:
                    checks.append((ORDER_NOTE, function))
                label = f"{name}.{caller.name} → {path}.{function}({', '.join(params)})"
                yield "，".join([label, *details]), checks


def interface_notes(
    messages,
    project,
    *,
    examples=False,
    preserve=False,
    header_checks=True,
    state_checks=True,
    order_checks=True,
):
    """Bound both scanning and model input. No source execution, extra lookups or persisted call graph."""
    labels = []
    checks = {}
    for label, candidates in _relations(
        _visible_modules(messages, project),
        examples,
        preserve and examples,
        header_checks,
        state_checks,
        order_checks,
    ):
        if label not in labels and len(label) <= 200 and sum(map(len, labels)) + len(label) <= 420:
            labels.append(label)
            for note, example in candidates:
                if len(example) <= 104:
                    checks.setdefault(note, example)
        if len(labels) == 6:
            break
    if not labels:
        return ""
    lines = [CONTRACT_HINT, json.dumps(labels, ensure_ascii=False)]
    for note, example in checks.items():
        line = json.dumps(example, ensure_ascii=False) + " " + note
        prefix = [EXAMPLE_HINT] if len(lines) == 2 else []
        if len("\n".join([*lines, *prefix, line])) <= 800:
            lines.extend([*prefix, line])
    return "\n".join(lines)
