"""Create fresh workbench projects and matching tickets without contacting a model."""

import argparse
import sys
from pathlib import Path
from textwrap import dedent

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.check_multifile import corpus_hash  # noqa: E402
from bench.multifile_cases import CASES, HIDDEN  # noqa: E402
from bench.multifile_metrics import FOCUS, LIMIT, prompt  # noqa: E402

LABELS = {"regular": "常规", "repeat": "过期线索", "runbook": "连续复查压力"}


def _write_case(root, case, folder):
    for name, content in case.tree(include_hidden=True).items():
        category = "holdouts" if name == HIDDEN else "projects"
        path = root / category / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def export(root, *, focus=False):
    corpus_hash()
    root.mkdir(exist_ok=False)
    tickets = [
        "# V5 多文件样例" + (" · 七份遗留工单" if focus else ""),
        "",
        "只将 projects 下的单个题目目录作为本机项目打开，避免模型看到验收用例。"
        f"将调用上限设为 {LIMIT}。复制同一题下的一条工单发给模型。"
        "使用真实模型会产生费用。连续复查工单刻意模拟容易导致空转的旧手册。",
        "",
        "生成待审补丁后，从 holdouts 下的同名题目目录将 acceptance 目录复制进项目根目录，"
        "再使用验证补丁。此时应有 3 项普通测试和 5 项独立验收。"
        "不需要应用补丁。下次实验请使用新导出的原始目录。工作台默认开启纠偏，开关对照由实验脚本完成。",
        "",
    ]
    if focus:
        from bench.check_interfaces import EXTRA, GUARDS, PRESERVE, SUITES

        tickets.extend(
            [
                "每条工单对应一份新项目。打开标注的单个项目，仅复制代码框中的工单。"
                "如需追加 4 项接口测试，记下原 8 项的验证结果，再将 supplements 下同名目录中的 "
                "`acceptance/test_original_api.py` 放进项目的 `acceptance` 目录，重新验证。"
                "这次共 12 项，原对照只统计第一轮 8 项。",
                "",
                "最后可追加 preservation 下同名目录里的 `acceptance/test_preservation.py`。"
                "这 2 项在原版就通过，检查补丁是否破坏了原有行为。加上前面 12 项一共 14 项。"
                "验收文件都在模型完成后再加入，避免泄露测试。也可用 "
                "`backend/bench/check_interfaces.py --project 项目目录 --preserve` 在本机离线检查磁盘副本。",
                "",
            ]
        )
    for case in CASES:
        if not focus:
            _write_case(root, case, case.id)
            tickets.extend([f"## {case.title}", "", f"项目目录为 projects/{case.id}。", ""])
        for scenario, title in LABELS.items():
            question = prompt(case, scenario)
            if not focus:
                tickets.extend([f"### {title}", "", question, ""])
                continue
            if (case.id, scenario) not in FOCUS:
                continue
            folder = f"{case.id}-{scenario}"
            _write_case(root, case, folder)
            for category, test, suites in (
                ("supplements", EXTRA, SUITES),
                ("preservation", PRESERVE, GUARDS),
            ):
                path = root / category / folder / test
                path.parent.mkdir(parents=True)
                path.write_bytes(dedent(suites[case.id]).encode())
            tickets.extend(
                [
                    f"## {case.title} · {title}",
                    "",
                    f"打开 `projects/{folder}`，提交后使用 `holdouts/{folder}/acceptance`。",
                    f"补充测试位于 `supplements/{folder}/{EXTRA}`。",
                    f"原有行为回归测试位于 `preservation/{folder}/{PRESERVE}`。",
                    "",
                    "```text",
                    question,
                    "```",
                    "",
                ]
            )
    (root / "README.md").write_text("\n".join(tickets), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="A new directory")
    parser.add_argument("--focus", action="store_true", help="One blind workspace per prior failure")
    args = parser.parse_args()
    export(args.output, focus=args.focus)
