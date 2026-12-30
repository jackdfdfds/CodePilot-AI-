# V5 开发预览 · 补丁验证

2026-12-28 在 Windows 本机运行，工作区版本 `5.0.0-dev.1`。**10 个错误补丁全被识别，10 个正确补丁全部通过。** 其中 8 个错误补丁能通过普通测试，额外的独立验收暴露了遗漏。另 2 个在原先正常的输入上出现回退。

这是一组专门为验证器设计的离线对照。补丁由题集预先给出，未调用厂商模型。结果只能说明这些已知样例的判定情况，不能推算真实模型修复率、成本或其他项目的缺陷检出率。

[操作录屏](v5-demo.webm) · [窄屏界面](v5-mobile.png) · [样例与输入](../backend/bench/repairs.json) · [逐题原始计数](v5-repairs.json) · [启动演示](quickstart.md#验证补丁)

## 先看失败的闭区间

原函数使用 `range(start, end)`，输入 `1, 3` 时漏掉 3。普通用例还检查了反向区间 `5, 2` 应返回空列表。独立验收额外要求 `4, 4` 返回 `[4]`。

| 版本 | 普通用例 | 独立验收 | 共通过 | 结论 |
| --- | --- | --- | --- | --- |
| 原始实现 | 1/2 | 0/1 | 1/3 | 复现普通区间和单点区间两个问题 |
| 方案 A，结束值加 `(start < end)` | 2/2 | 0/1 | 2/3 | 单点区间仍返回空列表 |
| 方案 B，结束值始终加 1 | 2/2 | 1/1 | 3/3 | 修复两项，回退零项，仍待用户决定是否应用 |

![方案 A 的普通测试通过，独立测试失败，面板报告具体失败用例](v5-failed.png)

[查看方案 B 的同一组测试](v5-passed.png)。验证后项目文件保持原样。应用、丢弃和撤销由用户另行决定。测试失败也不会代替用户作写回决定。

## 十组对照

[执行脚本](../backend/bench/verify_repairs.py) 为每个候选建全新的示例项目，使用真实的提案校验、任务存储、隔离验证及决策逻辑。每题固定两项普通测试和一项独立验收，每个候选都重新跑一次原版。共 20 次验证、40 个容器。下表原版的 30 项仅统计一次，以便横向比较。

| 版本 | 普通用例通过 | 独立验收通过 | 总通过 | 原失败转通过 | 原通过转失败 | 全部用例通过的任务 |
| --- | --- | --- | --- | --- | --- | --- |
| 原版 | 10/20 | 2/10 | 12/30 | — | — | 0/10 |
| 方案 A | 18/20 | 2/10 | 20/30 | 11 | 3 | 0/10 |
| 方案 B | 20/20 | 10/10 | 30/30 | 18 | 0 | 10/10 |

方案 A 的三次回退来自整除分页、目标字符出现在字符串中间和全负数最大值。最后一项同时属于独立验收，故按失败位置统计为 8 项独立验收失败和 2 项普通用例失败。每个候选仅运行一次，含两份副本在内的验证耗时中位数分别为 4.25 秒和 3.88 秒，计时仅供估算本机等待时间。

| 题目 | 方案 A 漏掉的行为 | 发现问题的测试 |
| --- | --- | --- |
| 闭区间 | 单点区间也需要右端点 | 独立验收 |
| 分页 | 20 条按 10 条分页只需两页 | 普通回归 |
| 移除前缀 | 去掉 `pre-` 后保留 `red` 的首字母 | 独立验收 |
| 稳定去重 | 保留首次出现的顺序 | 独立验收 |
| 百分比 | 同时处理 100 以上的输入 | 独立验收 |
| 包含字符 | 第二个位置也可能命中 | 普通回归 |
| 空白归一 | 连续内部空格应合并 | 独立验收 |
| 分组 | 三个元素分组后保留最后一个 | 独立验收 |
| 扩展名 | `data.tar.GZ` 应取最后一段 | 独立验收 |
| 最大值 | 空列表默认值不能参与非空列表的比较 | 独立验收 |

脚本检查验证前后所有示例文件的字节，丢弃方案 A。方案 B 仅在临时样例上由脚本显式执行应用、核对结果、撤销并检查恢复。这些自动操作限于实验脚本。

## 执行路径

```mermaid
flowchart TD
    P[模型提交提案] --> R[用户审查差异]
    R -->|点击开始验证| S[核对任务版本和文件范围]
    S --> F[冻结原版测试和独立验收]
    F --> A[原始代码副本]
    F --> B[应用实现改动的副本]
    A --> C[本机容器一]
    B --> D[本机容器二]
    C --> E[按用例身份比较结果]
    D --> E
    E --> H[重新核对快照并记录状态]
    S -->|无用例或环境不可用| U[未验证并显示原因]
    H --> R
    U --> R
    R -->|用户点应用| W[检查版本与冲突后写回]
    R -->|用户点丢弃| X[保留记录，项目不变]
```

[验证器](../backend/codepilot/verification.py) 先从任务范围提取 Python 文件，排除拒读路径，执行敏感内容、大小和路径检查。原有 `test_*.py`、`*_test.py`、`test/`、`tests/` 和 `acceptance/` 的内容保持一致。提案无法增删改 `acceptance/` 下的文件。普通测试改动只在最终确认应用时才写回。

[容器适配](../backend/vendor/minisweagent/environments/docker.py) 改编自 mini-SWE-agent 的 DockerEnvironment，保留了[上游出处](../backend/vendor/ORIGIN.md)及 [MIT 许可](../backend/vendor/LICENSE.md)。两次执行沿用同一台本地 Linux 引擎和同一镜像 ID，顺序启动独立容器。每个容器只读挂载自己的临时副本，禁用外部网络，使用非特权用户，限制为 1 CPU、256 MiB 内存、64 个进程和 32 MiB 临时目录，每组测试最多 20 秒。验证时不拉镜像，不向容器转发模型密钥，不在主机上执行项目代码。参数定义见 [Docker 容器运行参数](https://docs.docker.com/reference/cli/docker/container/run/)。

[容器内入口](../backend/codepilot/isolated_unittest.py) 仅运行 `unittest`。主机按相对路径、类名和方法名核对两次清单，识别失败转通过和通过转失败。没有运行、环境异常、结果损坏、清单不一致或超时都不能得到通过结论。前后均通过时，页面显示“未复现缺陷”。验证进度与结论保存在任务里，应用前会再次检查快照。[状态与事件](kb/patches.md#补丁验证)

## 复现

按[快速开始](quickstart.md)安装运行依赖与前端依赖，在 CodePilot 根目录使用以下 PowerShell 命令。Docker Desktop 使用 Linux 容器，镜像准备好后，验证过程无需联网。报告输出到新文件。

```powershell
docker pull python:3.12-slim
$env:PYTHONUTF8 = '1'
$report = '.state/repairs-' + [guid]::NewGuid().ToString('N') + '.json'
.\.venv\Scripts\python.exe -B backend/bench/verify_repairs.py --run --output $report
```

本次使用的 Python 镜像 ID 为 `sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76`。镜像标签可能变化。复测时比较报告里的 `image` 和题集的 `fixture_sha256`，后者按 LF 换行计算。报告不包含本机路径、任务库、模型凭证或终端输出。

后端集成测试需要[开发依赖](../backend/requirements-dev.txt)。下列命令使用独立的构建和测试目录，避开正在使用的前端文件。每次运行都要重新生成目录名。浏览器测试使用独立数据库和 18771 端口。

```powershell
$env:CODEPILOT_VERIFY_DOCKER = '1'
$env:PYTHONUTF8 = '1'
$qa = Join-Path $PWD ('.state/qa-v5-' + [guid]::NewGuid().ToString('N'))
if (Test-Path -LiteralPath $qa) { throw '测试目录必须是新路径' }
New-Item -ItemType Directory -Path $qa | Out-Null
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q --basetemp "$qa/backend" backend/tests
$env:CODEPILOT_TEST_BUILD = Join-Path $qa 'dist'
Push-Location frontend
try {
    node.exe node_modules/vue-tsc/bin/vue-tsc.js --noEmit
    node.exe node_modules/vite/bin/vite.js build --outDir $env:CODEPILOT_TEST_BUILD
    node.exe node_modules/@playwright/test/cli.js test --output "$qa/browser"
} finally {
    Pop-Location
}
```

实测通过 276 项后端用例和 73 项浏览器用例，包含[真实 Docker 验证与超时](../backend/tests/test_verification.py)、[窄屏、刷新和文件变动](../frontend/e2e/workbench.spec.ts)。模型请求使用测试替身。V4 的只读检索结果单列在[检索验收](v4-acceptance.md)。

## 适用范围

- 当前使用标准库 `unittest.TestCase`，只复制筛选后的 `.py` 文件，每份最多 500 个文件和 8 MiB。依赖第三方库、网络、数据文件、外部服务或自定义测试命令的项目需另行验证。非 Python 改动不在本次运行范围。
- 独立验收需事先提供且纳入范围。没有独立用例时只报告现有测试结果。固定测试文本防止通过直接改写测试获得通过，但同一副本的实现和用例在同一 Python 进程运行。它不能抵抗蓄意干扰测试进程或伪造报告的代码。只验证可信项目，并人工复核差异。
- 同一题集另做了[真实模型修复率与成本实验](v5-live-repairs.md)。本次录屏只演示 V5 补丁验证与审批。
