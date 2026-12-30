"""Copied into the disposable container. Never import project code on the host."""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

HERE = Path("/check")
ROOT = HERE / "work"


class Results(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.cases = {}
        self.incomplete = False

    def startTest(self, test):
        super().startTest(test)
        self.cases[test] = "unknown"

    def addSuccess(self, test):
        self.cases[test] = "pass"

    def addFailure(self, test, err):
        self.cases[test] = "fail"

    def addError(self, test, err):
        if test not in self.cases or isinstance(err[1], ImportError):
            self.incomplete = True
        else:
            self.cases[test] = "error"

    def addSubTest(self, test, subtest, err):
        if err is not None:
            self.addError(test, err)

    def addSkip(self, test, reason):
        if test not in self.cases:
            self.incomplete = True
        self.cases[test] = "skip"

    def addExpectedFailure(self, test, err):
        self.cases[test] = "skip"

    def addUnexpectedSuccess(self, test):
        self.cases[test] = "fail"


def main():
    tests = json.loads((HERE / "tests.json").read_text(encoding="utf-8"))
    records = []
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]
    for i, rel in enumerate(tests):
        path = ROOT / rel
        saved = sys.path.copy()
        # Support a project opened one directory above the Python package.
        sys.path[:0] = [str(path.parent), str(path.parent.parent)]
        try:
            name = f"case_{i}"
            if (path.parent / "__init__.py").is_file():
                name = ".".join(Path(rel).with_suffix("").parts)
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            suite = unittest.TestLoader().loadTestsFromModule(module)
            expected = suite.countTestCases()
            result = Results()
            suite.run(result)
            if not expected or result.incomplete or len(result.cases) != expected:
                return 2
            for case, status in result.cases.items():
                records.append([rel, type(case).__name__ + "." + case._testMethodName, status])
        except BaseException:
            return 2
        finally:
            sys.path[:] = saved
    Path("/tmp/result.json").write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
