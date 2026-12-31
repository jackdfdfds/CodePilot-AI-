# 改完一个模块，如何验证？

先跑与改动直接相关的用例，再决定是否需要完整回归。下列命令在 CodePilot 仓库根目录执行。[启动脚本](../../start.ps1)安装的是运行依赖。若提示找不到 `pytest`，请在同一个虚拟环境里安装[开发依赖](../../backend/requirements-dev.txt)，命令见 [V4 验收报告的复现步骤](../v4-acceptance.md#复现)。

| 涉及行为 | 先跑的测试文件 | 关键检查 |
| --- | --- | --- |
| 启动与离线模式 | [test_workbench.py](../../backend/tests/test_workbench.py) · [test_catalog.py](../../backend/tests/test_catalog.py) | 同一任务库拒绝第二个实例，离线模式禁止模型任务。按钮缺失另查[前后端版本](startup.md) |
| 读取授权和上下文 | [test_run_permissions.py](../../backend/tests/test_run_permissions.py) · [test_context.py](../../backend/tests/test_context.py) | 拒绝后不能从后续查询恢复，摘要不能扩大权限或用尽最后一次回答 |
| 重复提醒和暂停 | [test_progress.py](../../backend/tests/test_progress.py) | 相同结果按轮计数，继续查找不能替代授权 |
| 多文件任务提前中止 | [test_edit_recovery.py](../../backend/tests/test_edit_recovery.py) | 超量批次最多执行三项，未执行项不能用作修改依据，补查和提案共享原有请求上限 |
| 检索与精确引用 | [test_retrieval.py](../../backend/tests/test_retrieval.py) · [test_citations.py](../../backend/tests/test_citations.py) | 检索降级、旧结果、未读行号和应用补丁后的缓存 |
| 写入和撤销 | [test_patches.py](../../backend/tests/test_patches.py) | 未读文件、整批冲突、写入失败、撤销前再次检查 |
| 隔离验证和结果同步 | [test_verification.py](../../backend/tests/test_verification.py) · [浏览器用例](../../frontend/e2e/workbench.spec.ts) | 固定测试、防止重复执行、错误补丁、超时、结果过期、跨刷新恢复 |
| 真实模型计量和验收口径 | [test_live_repairs.py](../../backend/tests/test_live_repairs.py) | 使用模拟请求核对缓存、预算、失败费用、验收隔离和汇总计算，测试本身不发起付费调用 |

## Windows 后端回归

`pytest --basetemp` 会清空指定位置。**每次使用全新的子目录**，不可直接指定 `.state`、已有工作目录或真实项目。以下命令运行整个后端测试集。单测时可把最后的 `backend/tests` 替换为表中的文件路径。

```powershell
$env:PYTHONUTF8 = '1'
$base = Join-Path $PWD ('.state/qa-' + [guid]::NewGuid().ToString('N'))
if (Test-Path -LiteralPath $base) { throw '测试目录必须是新路径' }
New-Item -ItemType Directory -Path $base | Out-Null
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --basetemp $base backend/tests
```

## V5 本机 Docker 集成

默认跳过需要 Docker 的用例。先按[验证补丁](../quickstart.md#验证补丁)准备镜像。在当前 PowerShell 设置 `$env:CODEPILOT_VERIFY_DOCKER = '1'` 后，再运行上面的命令。浏览器回归需构建 V5 页面，使用端口 18771 和独立测试库。真实容器只负责运行测试样例，浏览器中的模型调用使用替身。完整命令与离线样例见[V5 复现说明](../v5-verification.md#复现)。

## 真实模型修复实验

在仓库根目录运行 `.\.venv\Scripts\python.exe -B backend/bench/audit_repairs.py` 即可离线复核[逐次记录](../v5-live-repairs.json)。[核算器](../../backend/bench/audit_repairs.py)会比对题集摘要、离线基线、三组各 10 个任务、独立验收和价格。它核对按用量计算的成本，无法代替厂商结算单。

[live_repairs.py](../../backend/bench/live_repairs.py) 的 `trial` 为每次运行分配隔离项目、索引和数据库。模型结束后才加入独立用例。默认组走工作台的 `WorkbenchAgent`，另外两组通过 [Runner.agent_type](../../backend/codepilot/agent.py) 在实验进程内切换，HTTP 请求无法选择。真实运行需要显式 `--execute`、币种预算和费率。复现前核对[计费与命令](../v5-live-repairs.md#复核与复现)。

## 多文件纠偏实验

用 `backend/bench/audit_multifile.py` 离线核对[主实验](../v5-multifile.json)。加 `--report docs/v5-multifile-stress.json` 复核单独的持续复查压力实验。核算会检查每对任务的首轮请求摘要、模型用量、缓存、费用、通知、暂停选择、下一轮实际收到的提醒以及原版与补丁测试计数。加 `--replay` 才会在本机 Docker 运行存档的合成补丁。上述操作都不发模型请求。[完整命令和限制](../v5-multifile.md#复核与复现)

[基线检查](../../backend/bench/check_multifile.py)对 10 题分别跑原版、部分修复和完整参考修复。每题 3 项普通测试、5 项独立验收。部分修复须通过普通测试且至少一项独立验收失败。[真实实验](../../backend/bench/live_multifile.py)只在模型任务结束后才把独立用例写入合成目录。关闭组仅跳过 `_check_progress`，仍受工具、授权和预算约束。暂停时实验程序统一选择继续。[测试入口](../../backend/tests/test_multifile.py) · [导出可手动测试的项目](../../backend/bench/export_multifile.py)

## 多文件中止对照

在仓库根目录运行 `.\.venv\Scripts\python.exe -B backend/bench/audit_multifile.py --recovery --table`，离线核对两批[模型实测](../v5-recovery.md)。两组都保留纠偏，旧策略由 [BeforeRecovery](../../backend/bench/live_multifile.py) 在独立实验任务中设置。检查 `returned_tools` 可看到服务商实际请求的工具种类与数量，`trace` 记录本地接受的动作，`batch_hint` 与 `budget_hint` 对应下一轮的未执行项提示和剩余次数提示。独立重放时分别使用 `--report docs/v5-recovery.json --replay` 和 `--report docs/v5-recovery-stress.json --replay`。这些命令不调用大模型。

## 提案纠错和跨文件接口

在仓库根目录运行 `./.venv/Scripts/python.exe -B backend/bench/audit_multifile.py --completion --table`。脚本用上轮存档还原七份失败工单，核对每对的首个请求、8 次上限、退回原因、提示、验收结果和逐次用量。可按以下字段核对[实验记录](../v5-completion.md)。

- `full` 是全量 30 对，`original_seven` 是其中上轮未过的 7 对。`all_seven` 包含这 7 对与两轮追加复测，共 21 对。不能把 21 直接加到 30 上。
- `examples` 单列增加原调用示例后的 12 对工单。每份工单都重新运行对照组。查看 `example_tasks` 和逐次请求中的 `example_hint`，确认实际送到模型的提示。题目有适合展示的调用点时，模型仍可能因为没有读取对应文件而看不到示例。
- `at_limit` 是用满 8 次的任务数，`no_proposal_at_limit` 只统计用满且未交提案。隐藏和公开测试失败数可能重叠。`development_total` 包含初版、示例版和连接中断前的已用费用。

运行 `./.venv/Scripts/python.exe -B backend/bench/check_interfaces.py` 核对[补充验收](../../backend/bench/check_interfaces.py)，加 `--table` 生成分题表，加 `--replay` 可在本机隔离容器重放。对订单、CSV 和路由各补测 4 项。`also_passed` 只计入同时通过原 8 项和新增 4 项的任务，原始修复率保持不变。两条复核命令都不调用模型。排查提示遗漏时，先看调用类型、当前保留的读取结果及剩余上下文空间。回归覆盖[提案、范围与调用关系](../../backend/tests/test_edit_completion.py)以及[存档、计费和重放](../../backend/tests/test_completion_reports.py)。

增加 `--preserve --table` 会合并[补充接口结果](../v5-completion-interfaces.json)和[原有行为结果](../v5-completion-preservation.json)。`preserved` 要求全部 14 项通过。使用 `--preserve --replay` 可重放新加的两项，先核对原版、部分修复和参考实现都能通过。补充用例同样不会发送给模型。复核后额外修正的样例归入[独立记录](../v5-completion-review.json)，不参与模型得分。

已应用的七份样例可用 [`--project` 复测](../v5-completion.md#复测已经应用的样例)。该入口只从合成样例取固定的业务文件、公开测试和兼容文件，另加固定的隐藏与补充测试。默认共 12 项，配合 `--preserve` 在同一容器中验证 14 项。它只验证当前磁盘副本，不改已有验收记录。工作台若显示[仅公开测试通过](../v5-public-only.png)，先核对本次授权包含哪些测试。

## 原有行为回归和界面复测

本机统一入口应在启动响应中看到 `unified_tasks`，发送和追问均为 `intent=auto`。先提问，再按方案修复，刷新后只问理由。核对新回答没有额外提案、之前的提案仍待审，且不会带入一次性授权。见[后端用例](../../backend/tests/test_unified.py)。右栏切换时区分用户主动选中的文件、手动审查和自动打开的提案。验证方式见[面板规则](patches.md#发送时右栏如何保留)和[浏览器用例](../../frontend/e2e/workbench.spec.ts)。模拟慢回执、相同问题的两次不同请求和提交期间的写操作，避免只检查发送结束后的画面。

复测[连续发送](agent.md#连续发送)时，展开首轮记录再追问两次。检查原输入框和消息节点仍在、记录仍展开、已显示的历史没有重复请求。延迟首轮创建回执，让实时进度先到，观察整个提交期间是否插入“返回当前对话”或“正在打开”。停止流式追问后，从上一条有效回答继续，核对单次读取许可已清除。

排查[长回复的滚动范围](patches.md#长回复的滚动范围)时，使用足以超过视口高度的多行问题，展开操作记录，打开“查看项目目录”，再完成提案。浏览器用例的 `expectWorkbenchInPlace` 检查整页没有额外高度，顶栏仍在顶部，底部无留白。还要验证右栏位置、正文可见、刷新定位和手动上翻后的“回到最新消息”。

首批两份 CSV 和一份路由使用 `preserve-focus`，三类项目的全部九种工单使用 `preserve-scope`。两组对照都保留原调用示例，新版增加原有行为提示。最终复测 `preserve-final` 还在新版中检查独立表头入口，覆盖三张目标和额外的 CSV 过期线索题。计分包括未交提案的任务，候选相同时仅容器重放去重。每单把 3 项公开、5 项隐藏、4 项接口和 2 项原有行为测试放入同一个容器。先读[实验口径和结果](../v5-preservation.md)，再从仓库根目录离线核对。

```powershell
foreach ($set in 'focus', 'scope', 'final') {
    .\.venv\Scripts\python.exe -B backend/bench/audit_preservation.py --report "docs/v5-preserve-$set.json" --checks "docs/v5-preserve-$set-checks.json" --table
    if ($LASTEXITCODE) { throw "核对失败 $set" }
}
```

添加 `--replay` 时使用已准备的本机 Docker 重放并逐项对比存档。两种方式均不调用厂商。新增实验保留独立结果文件，避免混用 [8 项初验](../../backend/bench/audit_multifile.py)和 [14 项复核](../../backend/bench/audit_preservation.py)。定位测试口径变动时看[报告负例](../../backend/tests/test_preservation_reports.py)。

## 开源仓库修复对照

[10 题报告](../v5-oss.md)以 `1620231` 对照原版 `eea7bc9`。先核对归档，再区分「正式提交且验证通过」和「预算截止时改动能通过」。后者会统计未发最终提交命令的工作区，不能把它算成正式交付。两种口径的分母都保留全部 10 题。

```powershell
.\.venv\Scripts\python.exe -B backend/bench/oss_results.py audit docs/v5-oss.json
.\.venv\Scripts\python.exe -B backend/bench/oss_compare.py
.\.venv\Scripts\python.exe -B backend/bench/oss_budget.py compare
```

最后一条命令离线对照[两档调用上限](../v5-oss-12.md)。它核对两份归档摘要、允许变化的预算字段、样本顺序、补丁和计量，分别汇总第 9～12 次费用与整轮费用变化。完整重建 12 次实验请用[独立评测副本](../v5-oss-12.md#从-git-对象重放补丁)。主目录的 `oss_results.py` 固定在原始 8 次协议，不能直接给它传 12 次归档。

上述命令只复核已有记录。要执行测试，按[重放步骤](../v5-oss.md#从公开仓库重放)拿到 Git 对象、依赖和镜像，然后在无网络容器复核测试集合、跳过项与官方修复。评测执行 pytest，不扩大应用内置的 unittest 验证范围。旧记录依赖锁定脚本的摘要。修改协议或算法时保留该版本，并给新实验单独建目录。本节的 `oss_live.py live` 会发起付费模型请求，`reconcile` 只查询余额。

Windows 下单独跑这 14 项检查时，若测试通过后又看到 `pyreadline3` 的 `Console.__del__` 句柄警告，可以在终端关闭 pytest 输出捕获复核。按上文的方法另建全新测试目录，将测试目标替换为 `backend/tests/test_oss_reports.py` 并加 `-s`。本次在启用捕获时复现警告，关闭后 14 项通过且正常退出。

## 同文件检查的两轮对照

在仓库根目录核对[原 10 题和新增 6 题](../v5-local-checks.md)。以下命令只读两份归档，不需要 Docker、网络或密钥。

```powershell
.\.venv\Scripts\python.exe -I -B backend/bench/oss_transfer.py compare
.\.venv\Scripts\python.exe -I -B backend/bench/oss_reverse.py compare
.\.venv\Scripts\python.exe -I -B backend/bench/oss_reverse.py paired
```

前两条分开计算首轮和反向复测，第三条逐题核对控制组、版本、首个请求摘要和顺序，再汇总两轮。每个版本对同一题有两次独立生成，合并分母是尝试数。另按[重放步骤](../v5-local-checks.md#重放补丁)可用断网容器重新评分。只有显式执行 `oss_transfer_live.py live` 或 `oss_reverse.py live` 才会为本实验调用模型。不要将带有私有计量和运行数据的工作目录提交到仓库。

按上面的 Windows 方式建立独立测试目录，测试目标选 [test_local_checks.py](../../backend/tests/test_local_checks.py) 和 [test_oss_transfer.py](../../backend/tests/test_oss_transfer.py)。前者检查实际进入请求的建议，后者检查两个版本、测试快照、逐次费用和配对是否一致。新增缺陷先固定题面和上游提交，保留已经锁定的评测脚本及归档。

## 边界检查与签名复核

按本页 Windows 后端回归方法使用新目录。专项测试可选 [test_boundary_guidance.py](../../backend/tests/test_boundary_guidance.py)、[test_iterator_checks.py](../../backend/tests/test_iterator_checks.py)、[test_numeric_checks.py](../../backend/tests/test_numeric_checks.py)、[test_order_checks.py](../../backend/tests/test_order_checks.py)、[test_signatures.py](../../backend/tests/test_signatures.py) 和 [test_boundary_probes.py](../../backend/tests/test_boundary_probes.py)。同时跑 [test_unified_multifile.py](../../backend/tests/test_unified_multifile.py) 核对历史请求摘要。

[多文件实验](../../backend/bench/live_multifile.py)的 `ArchivedAgent` 和 `ArchivedNoCorrection` 关闭新增检查，保留原先两组的区别。产品的 `WorkbenchAgent.boundary_checks` 默认开启，API 客户端没有对应开关。后续实验若要测新策略，应独立保存输入、版本、预算和报告。

[复核命令和结果](../v5-boundary-probes.md#如何重放)分两步。先用锁定的 Git 对象重建 64 份提案，核对签名提示和三个固定源码窗口。再加 `--docker` 运行 37 项补充测试，对比缺陷版本、上游修复与历史候选。两步都不请求模型，不读用户对话库。[归档](../v5-boundary-probes.json)仅用于诊断，原来的主评分保持不变。

## 统一入口多文件对照

[这轮实验](../v5-unified.md)的两组都从 `POST /api/runs` 发起，使用 `intent=auto`。旧的显式 `edit` 实验单独保留。先在仓库根目录核对两批共 30 对工单、策略顺序、首轮请求摘要、统一指令、逐次用量、补丁与测试记录。

```powershell
.\.venv\Scripts\python.exe -B backend/bench/audit_unified.py --table
```

去掉 `--table` 看各场景的修复、调用和费用明细。有 Docker 时，按下面的顺序重放原 8 项，以及库存、CSV、路由共 9 对工单的 14 项检查。这些命令不会发起模型请求。

```powershell
foreach ($file in 'v5-unified', 'v5-unified-stress') {
    .\.venv\Scripts\python.exe -B backend/bench/audit_multifile.py --report "docs/$file.json" --replay
    if ($LASTEXITCODE) { throw "重放失败 $file" }
}
.\.venv\Scripts\python.exe -B backend/bench/audit_unified.py --replay --table
```

定位库存问题时，先看[调用方与状态判断](agent.md)是否都在本轮授权上下文里。再用[历史补丁测试](../../backend/tests/test_unified_reports.py)独立复现取消未知订单后的首次预留。保留模型对库存和台账的更改，只还原调用方，能帮助区分是哪处修改破坏了行为。诊断副本不能计入模型成绩。

## 建库时复现过的两类环境问题

- **大量用例报“请选择具体项目”或 422**　先看样例项目的完整路径。Windows 默认临时目录可能位于 `AppData` 下。[workspaces.py](../../backend/codepilot/workspaces.py) 的 `check_root` 会拒绝祖先路径中的 `SKIP` 项。改用上面的新建目录，保留产品原有的路径保护。
- **只有链接相关用例报 WinError 5，或检索测试的 limited 断言失败**　检查测试环境能否在独立样例目录建立硬链接。[检索测试](../../backend/tests/test_retrieval.py) 的 `test_sensitive_files_links_and_recheck_after_retrieval` 在排序期间调用 `os.link`。如果这一步失败，向量排序可能进入降级路径，导致后面的断言也失败。先复核环境，再查检索逻辑。

## 如何验收知识库本身

1. 从仓库根目录和子目录分别检查 Codex 会话输入，确认出现项目导航与索引路径。可使用 `codex debug prompt-input` 在本机检查，不要把完整会话输入写入仓库。规则会指向索引，相关页面仍需按问题打开。
2. 在“项目文件”勾选 `docs/kb/`，再点文件树下方的“已选”限制搜索范围。为索引和每篇主题各准备一个用户会问的问题，检查首条结果是否指向对应页面，打开页面核对源码和测试链接。把测试问题留在独立的验证记录里。原句抄进本页会让关键词搜索优先命中这份清单。
3. 在独立副本里改一页，检查新关键词可以搜到、旧内容不会残留、无变化的下一次搜索不重新建块。若重命名文件，还要检查指向旧文件的链接。检索索引刷新不会自动修复 Markdown 链接。

## 验证范围

**边界检查和公开参数（2026-12-31）**　启用本机 Docker 后[后端 693 项、浏览器 89 项通过](../acceptance.md#2026-12-31-边界检查与公开参数审查)。[补充测试](../v5-boundary-probes.md)覆盖 M3、M2 和 H5 的缺陷版、官方修复及两轮共 12 份历史候选。37 项用例在各自的官方修复上全部通过。旧补丁的签名风险另行记录，没有新一轮真实模型评分。

**同文件检查（2026-12-30）**　[首轮](../v5-local-checks.json)和[反向复测](../v5-local-checks-reverse.json)共 64 份真实提案、397 次响应。两版每题上限 8 次，修复率均为 26/32。H1 和 S3 合计 1/4 → 4/4，其余原题 15/16 → 12/16，新题 10/12 → 10/12。费用 0.73553624 → 0.72643944 元。[83 项事后补测](../v5-local-probes.json)单独报告，包括 H4 显式参照时间这一处上游历史修复的兼容性问题。

**开源仓库预算复测（2026-12-30）**　[12 次归档](../v5-oss-12.json)含新跑的 20 次尝试、184 次响应和 12 份非空改动。原版与 CodePilot 正式交付并通过各 1 题、8 题，计入未提交的正确改动后各 2 题、8 题。两组费用合计 0.86969352 元。原版新增的交付仅 H2，上轮已改对。CodePilot 两次都未通过 H1 和 S3。

**开源仓库（2026-12-30）**　[归档](../v5-oss.json)含 20 次真实尝试、141 次响应和 14 份非空改动。限额为每题 8 次请求。原版与 CodePilot 截止时各通过 3 题和 8 题，正式提交并通过各 0 题和 8 题。两个系统的模板、工具和提交方式不同，不能据此推断某项单独功能的收益。

**统一入口与库存（2026-12-30）**　[30 对工单](../v5-unified.md)全部用 `auto` 重跑，按完整验收通过 25/30 → 28/30，调用 157 → 168，按量 0.34028736 → 0.37960672 元。库存订单 2/3 → 3/3，两组各 17 次。新版未通过的两张连续复查工单分别为折扣分摊未交补丁、游标翻页顺序错误。

**CSV、路由和发送面板（2026-12-29）**　[最终版目标三单](../v5-preservation.md#最终版独立复测)各四轮，按 14 项全过计 4/12 → 12/12，调用 74 → 74，按量 0.14169120 → 0.14416016 元。额外一张 CSV 含在最终四单 4/16 → 16/16 中。前一阶段扩展组 11/18 → 16/18，出现一次库存失败。三批共 545 次请求，约 1.06 元。每批独立重放两遍，结果一致。开启 Docker 集成后完整后端 436 项、浏览器 82 项通过，另有跨尺寸的独立界面复测。详见[验收记录](../acceptance.md)。

**调用预算与隐藏验收（2026-12-28）**　上轮失败的 7 张工单，调用示例版按原 8 项重新对照通过 4/7 → 7/7，模型请求 47 → 43 次，按用量估算 0.09719 → 0.08639 元。每单追加 4 项检查，全部 12 项通过 3/7 → 7/7。再加 2 项原有行为测试，全部 14 项通过 2/7 → 4/7。当时的调用示例版只跑了 12 对，前一版全量 30 对通过 24/30 → 25/30。开启 Docker 集成后，后端 414 项、浏览器 76 项通过。详见[各阶段的范围与成本](../v5-completion.md)。

**多文件纠偏实验（2026-12-28）**　DeepSeek Flash 60 个任务、309 次请求，按量 0.53863668 元。主实验关闭 9/20、开启 11/20，实际触发提醒的工单通过数和调用数相同。持续复查压力组关闭 2/10、开启 6/10，调用数均为 78。31 份提案的 Docker 重放结果与首次验收一致。后端开启 Docker 集成后 308 项、浏览器完整回归 73 项通过。参见[多文件报告](../v5-multifile.md)。

**真实修复实验（2026-12-28）**　DeepSeek Flash 共 54 次调用，单次组 8/10、关闭纠偏 10/10、V5 默认 10/10。未触发纠偏。按量计价 0.08300608 元，与余额即时差额 0.02 元不一致，最终实扣未核实。实验配套改动后完整后端 285 项通过，浏览器专项 8 项通过。详见[真实对照报告](../v5-live-repairs.md)。

**V5 开发预览（2026-12-28）**　开启 Docker 集成后后端 276 项、浏览器 73 项全部通过。Windows 本机 Docker 分别运行原版和补丁，真实测试覆盖了独立验收失败、隔离限制和超时清理。另对 10 组预设补丁执行了 20 次独立验证，结果见[验收记录](../v5-verification.md)。没有调用真实厂商或重新测量 BGE 检索质量。

**补充启动页后（2026-12-28）**　在隔离副本中用离线服务检索六页知识库。每页一道问题，调整导航后用同一组问题复测，BM25 首条结果均指向预期页面。另核对了范围过滤、增量更新、未修改时零更新和旧预览返回 409。该组问题用于调试，不能代表新问题的命中率。

补充启动页当时的 `pytest` 专项回归有 71 项通过。另有一项硬链接用例在沙箱内的 `limited` 断言失败，在沙箱外用新建临时目录单独复测通过。共 72 项，覆盖启动、读取授权、重复查询、检索、引用和补丁等路径。那次浏览器兼容用例仅核对了断言，未重跑浏览器、真实厂商模型或 BGE 评测。

### 早期记录

2026-12-28 初次建库记录显示，在 Windows 本地工作区允许创建样例硬链接后，完整后端测试 **259 项通过**。[conftest.py](../../backend/tests/conftest.py) 中的 `local_client` 默认使用模拟厂商和独立测试库。那次检查未运行浏览器回归、真实模型调用或重新测量向量检索质量。固定题集和模拟回复的验证范围见 [V4 验收报告](../v4-acceptance.md)。

初次建库时通过 Codex 输入诊断核对了全局规则、项目规则和另一仓库的隔离。对当时的五个页面各用一道主题相关问题做本地 BM25 检索，检查索引更新和跨项目隔离。这些是已知页面的功能检查，不能据此估算任意问题的回答准确率，或保证模型每次都遵守维护约定。

[返回索引](index.md) · [问答流程](agent.md) · [检索路径](retrieval.md) · [补丁写回](patches.md)
