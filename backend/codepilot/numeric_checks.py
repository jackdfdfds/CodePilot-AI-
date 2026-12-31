"""Check the order of numeric conversions in one visible Python definition."""

import ast

from .interfaces import _bindings, _body

NUMERIC_CHECK = (
    "数值转换自检。已读分支先用 int 转换参数，正负无穷可能在后续检查前就触发 OverflowError。"
    "按执行顺序分别推演 NaN、正负无穷和超大有限值，核对首次转换前的判断、"
    "原有溢出行为和新增调用所需的导入。"
)


def _partial_fallback(block):
    """Require an explicit return on a conversion error and no unknown or broader handler."""
    if block.finalbody:
        return False
    fallback = False
    for handler in block.handlers:
        types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
        if not types or not all(
            isinstance(t, ast.Name) and t.id in {"TypeError", "ValueError"} for t in types
        ):
            return False
        if isinstance(handler.body[0], ast.Return):
            fallback = True
    return fallback


def _leading_conversion(block):
    stmt = block.body[0]
    if not isinstance(stmt, (ast.Expr, ast.Assign, ast.AnnAssign, ast.Return)):
        return None
    call = stmt.value
    if (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "int"
        and len(call.args) == 1
        and not call.keywords
        and isinstance(call.args[0], ast.Name)
    ):
        return call.args[0].id
    return None


def _guarded(nodes, block, name):
    for node in nodes:
        if not isinstance(node, ast.Call) or node.lineno >= block.lineno or not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Name) and first.id == name:
            func = node.func
            if isinstance(func, ast.Name) and func.id in {"isfinite", "isinf"}:
                return True
            if isinstance(func, ast.Attribute) and func.attr in {"isfinite", "isinf"}:
                return True
    return False


def numeric_checks(fn: ast.FunctionDef) -> list[str]:
    """Only inspect direct parameters in a try, optionally under an if/else branch."""
    args = fn.args
    declared = (*args.posonlyargs, *args.args, *args.kwonlyargs)
    params = {
        a.arg
        for a in declared
        if not (isinstance(a.annotation, ast.Name) and a.annotation.id in {"str", "bytes", "int", "bool"})
    }
    nodes = list(_body(fn))
    bound = _bindings(nodes, module_scope=False)
    bound.update(arg.arg for arg in (*declared, args.vararg, args.kwarg) if arg)
    bound.update(node.name for node in nodes if isinstance(node, ast.ExceptHandler) and node.name)
    if bound.keys() & {"int", "ValueError", "TypeError"}:
        return []

    # An enclosing try could already catch overflow. Do not cross its boundary.
    pending = list(fn.body)
    while pending:
        block = pending.pop()
        if isinstance(block, ast.If):
            pending.extend(block.body)
            pending.extend(block.orelse)
        elif isinstance(block, ast.Try) and _partial_fallback(block):
            name = _leading_conversion(block)
            if name not in params or _guarded(nodes, block, name):
                continue
            earlier = (node for node in nodes if getattr(node, "lineno", 0) < block.lineno)
            if not _bindings(earlier, module_scope=False)[name]:
                return [NUMERIC_CHECK]
    return []
