"""Local review of existing public Python call signatures, without importing the project."""

import ast

from .interfaces import _bindings

SIGNATURE_RISK = "公开函数或方法的参数有变化，请核对原有调用是否兼容"


def _public(body):
    # Repeated definitions (including overloads and property setters) are ambiguous.
    bindings = _bindings(body)
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not node.name.startswith("_") and bindings[node.name] == 1:
                yield node


def _parameters(args):
    # Required keyword-only parameters use a missing node. An explicit None is a Constant.
    return (
        tuple(arg.arg for arg in args.posonlyargs),
        tuple(arg.arg for arg in args.args),
        args.vararg and args.vararg.arg,
        tuple(arg.arg for arg in args.kwonlyargs),
        args.kwarg and args.kwarg.arg,
        tuple(ast.dump(value) for value in args.defaults),
        tuple(ast.dump(value) if value is not None else None for value in args.kw_defaults),
    )


def _signatures(source):
    result = {}
    for node in _public(ast.parse(source.removeprefix("\ufeff")).body):
        if isinstance(node, ast.ClassDef):
            for method in _public(node.body):
                if not isinstance(method, ast.ClassDef):
                    result[node.name, method.name] = _parameters(method.args)
        else:
            result[None, node.name] = _parameters(node.args)
    return result


def signature_changed(before: str, after: str) -> bool:
    """A change warrants review, not rejection. Never evaluate defaults or annotations."""
    if before == after or "def" not in before or "def" not in after:
        return False
    try:
        old, new = _signatures(before), _signatures(after)
    except (SyntaxError, ValueError, OverflowError, RecursionError, MemoryError):
        return False
    return any(old[key] != new[key] for key in old.keys() & new.keys())
