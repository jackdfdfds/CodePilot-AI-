# CodePilot AI 项目知识库

CodePilot 在本机运行。用户可浏览和搜索项目，授权助手读源码，或审查修改提案。**检索命中、获准读取、生成提案、运行验证和写回文件各有独立条件。** 排查问题时先判断停在哪一步。

第一次接手时，从含有 [start.ps1](../../start.ps1) 和 [run.py](../../run.py) 的 `codepilot-ai/` 根目录开始。只想了解项目，可以先按[快速开始](../quickstart.md)打开本地文件夹，在“项目文件”中搜索，无需配置厂商密钥。

## 按问题查找

| 我想弄清什么 | 先读 | 对照实现 |
| --- | --- | --- |
| 如何启动，为什么页面缺少智能检索？ | [启动与版本核对](startup.md) · [快速开始](../quickstart.md) | [app.py](../../backend/codepilot/app.py) · [ProjectView.vue](../../frontend/src/ProjectView.vue) |
| 哪些操作会发给模型？离线时还能做什么？ | [文件访问与上下文](../context-workspaces.md#哪些内容会发送到模型) · [连接模型](../quickstart.md#连接模型) | [catalog.py](../../backend/codepilot/catalog.py) · [离线测试](../../backend/tests/test_catalog.py) |
| 谁决定读哪些文件？自动读取时为什么也会暂停？ | [一次问答的路径和权限](agent.md) | [agent.py](../../backend/codepilot/agent.py) · [progress.py](../../backend/codepilot/progress.py) |
| 搜到了却不能引用，向量检索失败怎么办？ | [智能检索与引用](retrieval.md) | [retrieval.py](../../backend/codepilot/retrieval.py) · [citations.py](../../backend/codepilot/citations.py) |
| 修改提案何时落盘，冲突能否撤销？ | [补丁审查与写回](patches.md) | [patches.py](../../backend/codepilot/patches.py) · [patch_io.py](../../backend/codepilot/patch_io.py) |
| 如何运行原版测试，怎么看独立验收和回退？ | [隔离验证和过期结果](patches.md#补丁验证) · [V5 对照记录](../v5-verification.md) | [验证器](../../backend/codepilot/verification.py) · [验证面板](../../frontend/src/PatchVerification.vue) |
| 真实模型修复了多少题，调用成本如何核对？ | [真实修复与费用](../v5-live-repairs.md) · [离线复核](verification.md#真实模型修复实验) | [实验脚本](../../backend/bench/live_repairs.py) · [逐次计量](../../backend/bench/deepseek_usage.py) |
| 多文件缺陷里，纠偏能减少重复查询吗？ | [实测与失败样本](../v5-multifile.md) · [复核方法](verification.md#多文件纠偏实验) | [合成题集](../../backend/bench/multifile_cases.py) · [配对实验](../../backend/bench/live_multifile.py) · [离线核算](../../backend/bench/audit_multifile.py) |
| 模型一次要读四个文件，为什么只显示三项？ | [超量查询与剩余请求](agent.md#多文件查询为什么只处理前三项) · [优化前后对照](../v5-recovery.md) | [流式解码](../../backend/codepilot/streaming.py) · [动作校验](../../backend/codepilot/providers.py) · [回归用例](../../backend/tests/test_edit_recovery.py) |
| 剩余请求快用完、补丁被拒或改坏跨文件调用时怎么处理？ | [提案纠错](patches.md) · [七份遗留工单](../v5-completion.md) · [复核与重放](verification.md#提案纠错和跨文件接口) | [调用关系](../../backend/codepilot/interfaces.py) · [行为测试](../../backend/tests/test_edit_completion.py) · [补充验收](../../backend/bench/check_interfaces.py) |
| 同一输入框如何提问和改代码，发送时如何保留右侧文件或提案？ | [追问与读取授权](agent.md#读取授权和追问) · [右侧面板](patches.md#发送时右栏如何保留) · [操作指引](../quickstart.md#审查修改) | [发送](../../frontend/src/App.vue) · [文件浏览](../../frontend/src/ProjectView.vue) · [浏览器回归](../../frontend/e2e/workbench.spec.ts) |
| 发送时为什么会闪出“正在打开”，追问怎样保留已展开的记录？ | [连续发送](agent.md#连续发送) · [界面复测](verification.md#原有行为回归和界面复测) | [会话状态](../../frontend/src/useWorkbench.ts) · [输入框](../../frontend/src/AskBox.vue) · [浏览器回归](../../frontend/e2e/workbench.spec.ts) |
| 生成结果后顶栏消失、底部留白怎么办？ | [长回复的滚动范围](patches.md#长回复的滚动范围) · [界面复测](verification.md#原有行为回归和界面复测) | [回复定位](../../frontend/src/App.vue) · [标题样式](../../frontend/src/style.css) · [浏览器回归](../../frontend/e2e/workbench.spec.ts) |
| 两份 CSV 的空字段和路由根路径回归修好了吗？ | [真实模型逐单对照](../v5-preservation.md) · [14 项重放](verification.md#原有行为回归和界面复测) | [离线复核](../../backend/bench/audit_preservation.py) · [提示隔离](../../backend/tests/test_preservation.py) · [报告测试](../../backend/tests/test_preservation_reports.py) |
| 真实仓库中，原版没提交但改对了算成功吗？ | [双口径对照和原始证据](../v5-oss.md) · [复核方法](verification.md#开源仓库修复对照) | [题面](../../backend/bench/oss_cases.json) · [计量](../../backend/bench/oss_live.py) · [验收](../../backend/bench/oss_results.py) · [测试](../../backend/tests/test_oss_reports.py) |
| 放宽模型请求上限后，多出的调用修好了哪些题？ | [8 次与 12 次对照](../v5-oss-12.md) · [复核方法](verification.md#开源仓库修复对照) | [预算与费用核算](../../backend/bench/oss_budget.py) · [原始记录](../v5-oss-12.json) · [回归测试](../../backend/tests/test_oss_budget.py) |
| 同文件里怎样检查时区和调用方？换成新缺陷还有效吗？ | [检查范围](agent.md#一个文件里怎样核对时区和辅助函数) · [开源缺陷复测](../v5-local-checks.md) · [离线复核](verification.md#同文件检查的两轮对照) | [实现](../../backend/codepilot/local_checks.py) · [新题](../../backend/bench/oss_transfer.json) · [两轮配对](../../backend/bench/oss_reverse.py) |
| 切片、空窗口、无穷值和分页有哪些检查？为何提醒核对公开参数？ | [触发条件](agent.md#哪些边界会收到检查建议) · [签名风险](patches.md#公开参数变化) · [复测方法](verification.md#边界检查与签名复核) | [边界测试](../../backend/tests/test_boundary_guidance.py) · [历史补丁复核](../v5-boundary-probes.md) · [签名比较](../../backend/codepilot/signatures.py) |
| 统一入口下，取消未知订单会阻止首次预留吗？30 组修复花了多少？ | [库存回归与逐单对照](../v5-unified.md) · [复核方法](verification.md#统一入口多文件对照) | [状态识别](../../backend/codepilot/interfaces.py) · [汇总核验](../../backend/bench/audit_unified.py) · [协议测试](../../backend/tests/test_unified_multifile.py) |
| 为什么显示“仅公开测试通过”？已应用的工单如何补测？ | [验证补丁](../quickstart.md#验证补丁) · [复测已应用的样例](../v5-completion.md#复测已经应用的样例) · [原有行为检查](../v5-completion.md#原有行为回归检查) | [验收状态](../../frontend/src/PatchVerification.vue) · [离线复测](../../backend/bench/check_interfaces.py) · [回归用例](../../backend/tests/test_completion_reports.py) |
| 改完跑哪些测试，怎么排除环境问题？ | [测试与排障](verification.md) | [测试配置](../../pyproject.toml) · [模拟服务](../../backend/tests/conftest.py) |

## 系统边界

- **浏览器**　[App.vue](../../frontend/src/App.vue) 负责提交，[useWorkbench.ts](../../frontend/src/useWorkbench.ts) 负责请求、接收更新和恢复会话。文件面板的本机搜索与向模型提问是两条入口。
- **本机服务**　[run.py](../../run.py) 的 `main` 默认在 `127.0.0.1:8765` 启动 FastAPI。[app.py](../../backend/codepilot/app.py) 的 `create_app` 注册工作区和任务接口，管理存储与检索索引的生命周期。
- **数据**　默认任务库是 `.state/workbench.sqlite3`，可由 `CODEPILOT_DB` 指定。搜索缓存位于所选数据库同级的 `<数据库文件名>.search` 目录。索引可重建，不能当成任务历史的备份。测试使用独立数据库。

## 版本与证据

本次开发预览包含 V3、V4 和 V5 的改动。核对版本时，分别检查 Git 提交、源码和正在运行的服务。

| 要确认的范围 | 核对结果与依据 |
| --- | --- |
| Git 提交 | `e8822ee` 是 V2.0 的开发基点。用 `git rev-parse HEAD` 查看本地提交，用 `git ls-remote origin refs/heads/main` 核对远程主分支。 |
| 源码版本 | [后端版本](../../backend/codepilot/__init__.py) 和 [前端版本](../../frontend/package.json) 均为 **5.0.0-dev.1**。已有[离线验证器对照](../v5-verification.md)、[短函数修复对照](../v5-live-repairs.md)、[多文件纠偏实验](../v5-multifile.md)、[提前中止优化对照](../v5-recovery.md)、[调用预算与隐藏验收对照](../v5-completion.md)、[原有行为回归对照](../v5-preservation.md)、[统一入口三轮实测](../v5-unified-smoke.json)、[统一入口 30 组对照](../v5-unified.md)、[10 个真实开源缺陷对照](../v5-oss.md)、[8 次与 12 次预算复测](../v5-oss-12.md)和[同文件检查的 16 题对照](../v5-local-checks.md)，尚未正式发布。 |
| 正在运行的服务 | 按[启动与版本核对](startup.md)检查浏览器连到的服务。工作区版本不能证明运行版本或发布状态。 |

旧交接单中“V4.0 尚未写入业务代码”描述的是开发起点。工作区已有实现和 [V4 检索验收](../v4-acceptance.md)。[历次验收](../acceptance.md)也保留了 V2、V3 的记录。验证范围见[测试与排障](verification.md)。

## 如何继续维护

在目标仓库内可以直接对 Codex 说“只读巡检知识库，列出证据已失效的说法”或“按本次改动同步知识库，保留无关内容”。行为改变时改主题，入口改变时改导航。决策动机需有记录，暂时无法证明的内容留作问题。
