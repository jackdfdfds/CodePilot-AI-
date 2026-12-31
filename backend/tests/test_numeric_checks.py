"""Evidence for numeric conversion order must come from one visible function."""

import ast

import pytest
from codepilot.numeric_checks import NUMERIC_CHECK, numeric_checks

SOURCE = """def render(raw, other):
    if isinstance(raw, Interval):
        result = raw
    else:
        try:
            int(raw)
            raw = float(raw)
            result = Interval(raw)
        except (TypeError, ValueError):
            return str(raw)
    return result
"""


def inspect(source):
    return numeric_checks(ast.parse(source).body[0])


def test_nonfinite_check_is_bounded_and_distinguishes_early_and_late_checks():
    assert inspect(SOURCE) == [NUMERIC_CHECK]
    late = SOURCE.replace("result = Interval(raw)", "if not math.isfinite(raw): return str(raw)")
    assert inspect(late) == [NUMERIC_CHECK]
    assert inspect(late.replace("raw", "private_name")) == [NUMERIC_CHECK]
    assert "private_name" not in NUMERIC_CHECK and "Interval" not in NUMERIC_CHECK
    assert "OverflowError" in NUMERIC_CHECK and "有限值" in NUMERIC_CHECK
    early = SOURCE.replace("int(raw)", "if not math.isfinite(raw): return str(raw)\n            int(raw)")
    assert not inspect(early)
    assert not inspect(SOURCE.replace("raw, other", "raw: str, other"))
    assert inspect(SOURCE.replace("raw, other", "raw: float | Interval, other")) == [NUMERIC_CHECK]


@pytest.mark.parametrize(
    "conversion",
    ["return int(raw)", "total = int(raw)", "total: int = int(raw)"],
)
def test_direct_casts_of_keyword_parameters_and_unrelated_guards(conversion):
    code = f"""def label(other, *, raw):
    if isinf(other):
        return None
    try:
        {conversion}
    except ValueError:
        return None
"""
    assert inspect(code) == [NUMERIC_CHECK]
    assert not inspect(code.replace("isinf(other)", "isinf(raw)"))
    assert not inspect(code.replace("isinf(other)", "math.isfinite(raw)"))


@pytest.mark.parametrize(
    "replacement",
    [
        "return int(unknown)",
        "return builder.int(raw)",
        "return int(raw, 10)",
        "return int(str(raw))",
        "return int(*raw)",
        'print("int(raw)")',
        "return lambda: int(raw)",
    ],
)
def test_no_inference_from_unrelated_calls(replacement):
    assert not inspect(SOURCE.replace("int(raw)", replacement))


@pytest.mark.parametrize(
    "handler",
    [
        "except ValueError: raise",
        "except (ValueError, OverflowError): return None",
        "except: return None",
        "except Exception: return None",
        "except (TypeError, Custom): return None",
        "except ValueError: return None\n    except OverflowError: raise",
        "except ValueError: return None\n    finally: return None",
    ],
)
def test_no_unhandled_overflow_inference_with_broad_or_unknown_handlers(handler):
    assert not inspect(f"def read(x):\n    try: return int(x)\n    {handler}")


@pytest.mark.parametrize(
    "prefix",
    [
        "int = parse",
        "from custom import cast as int",
        "ValueError = Other",
        "raw = read_str()",
        "if not math.isfinite(raw): return None",
    ],
)
def test_no_hint_for_local_shadowing_or_guarded_conversion(prefix):
    assert not inspect(SOURCE.replace("    if isinstance", f"    {prefix}\n    if isinstance"))


def test_no_hint_across_exception_scopes_or_when_builtin_is_a_parameter():
    assert not inspect(SOURCE.replace("raw, other", "raw, int"))
    assert not inspect(SOURCE.replace("raw, other", "raw, *int"))
    assert not inspect("""def label(x):
    try:
        try:
            return int(x)
        except ValueError:
            return None
    except OverflowError:
        return None
""")
