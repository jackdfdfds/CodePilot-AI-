# CodePilot AI

一个运行在本机的只读代码 Agent 工作台。打开自己的项目，勾选允许访问的文件，逐项审批模型的操作，再查看模型每轮使用了多少上下文。压缩历史之后，原始工具结果仍可回看。

**V1.1** · Vue 3 / TypeScript / Element Plus · FastAPI / WebSocket / SQLite · mini-SWE-agent / DeepSeek

[启动指南](./docs/quickstart.md)　·　[工作区与上下文实验](./docs/context-workspaces.md)　·　[V1.0 审批录屏](./docs/demo.mp4)　·　[V1.0 真实分析与失败案例](./docs/acceptance.md)

![导入公开仓库，选择两个文件并按行预览源代码](./docs/project-tree.png)

## 第一次运行

在 Windows 上准备 Python 3.10 或 3.11、Node.js 22.12+ 和 npm。首次启动会创建虚拟环境、安装依赖并构建前端。

```powershell
git clone https://github.com/jackdfdfds/CodePilot-AI-.git codepilot-ai
Set-Location codepilot-ai
.\start.ps1 -Offline
```

打开 [本机工作台](http://127.0.0.1:8765/)。以下两条路径都无需模型密钥。

1. **试试自己的项目**。点顶部的 **buggy_app → 本地文件夹**，浏览或粘贴项目的绝对路径。在左侧输入文件名筛选，按回车搜索代码，点击行号核对原文。勾选一两个文件，选择 **新建任务 → 开始练习**。也可以通过 **GitHub 仓库** 联网下载公开文本快照。
2. **观察一次压缩**。点 **上下文 → 离线策略对比 → 智能压缩 → 用此策略练习**。在内置项目中启动练习，依次批准目录和两个文件。第 3 轮生成摘要，第 4 轮显示压缩前后的估算值。切回第 2 轮仍能读到原始代码。

| 入口 | 可以观察什么 | 外部模型请求 |
| --- | --- | --- |
| 区间解析修复 | 6 轮预设回复。第 3 轮出现格式错误，第 5 轮复测从 2/4 变为 4/4，第 6 轮提交 | 无 |
| 项目文件分析 | 已脱敏的 DeepSeek 历史记录。8 轮、9 个动作。第 6、7 轮查询结果为空，末尾缺少退出状态 | 无 |
| 离线审批练习 | 走真实审批流程。在自选项目中最多读取前两个可用文件，返回预设的读取说明 | 无 |
| 离线策略对比 | 用同一份脱敏资料分别运行全量保留、历史截断和智能压缩 | 无 |
| DeepSeek 分析 | 根据问题申请浏览、搜索或分段读取，模型根据获准内容回答 | 需单独确认，按量计费。默认 4 次，可选 3～12 次，含摘要 |

真实模式需在后端环境设置 `DEEPSEEK_API_KEY`，然后使用 `.\start.ps1` 启动。每次分析前，页面会显示发送范围。密钥无需粘贴到网页。已有密钥时也可用 `-Offline` 禁用真实模型。

## 怎样控制上下文

工作台直接复用上游的三种上下文策略。每个任务独立设置窗口、阈值和请求上限。新任务默认使用智能压缩，实际分析的默认目标窗口为 65,536 Token，阈值为 90%。离线演示把窗口缩至 1,024 Token，方便观察策略触发。

| 策略 | 下一轮模型能看到的内容 | 固定练习的最后一轮输入估算 | 预设请求总数 |
| --- | --- | ---: | ---: |
| 全量保留 `full` | 原始任务与全部历史消息 | 997 | 3 |
| 历史截断 `truncate` | 原始任务和最近的完整轮次，调用与对应结果一起保留 | 917 | 3 |
| 智能压缩 `compact` | 原始任务和生成的历史摘要 | 583 | 4 |

这次练习中，压缩让最后一轮输入少了约 41.5%，同时增加了一次摘要请求。这组数据只反映固定样例的输入变化。真实成本还要计入摘要和其他轮次。见 [实验条件、复现命令与适用范围](./docs/context-workspaces.md)。

![相同练习中三种策略的最后一轮输入估算值](./docs/context-experiment.png)

## 一轮请求如何变成可控的动作

1. **提出请求**　页面用请求编号创建任务。后台复用 mini-SWE-agent 的主循环，一轮回复可以包含多个工具动作，也可以直接给出结论。
2. **逐个审批**　后端先检查工具和参数，再将具体动作置为待审批。每次同意只对应一个动作。拒绝会保留反馈，取消会阻止派发后续动作。
3. **执行与反馈**　后端在任务开始时固定文件范围，在读取前核对文件状态。内置练习额外检查内容指纹。拒绝某个文件后，同一任务内的后续读取和跨文件搜索都不能再访问它。
4. **决定下一轮输入**　策略只影响随后发给模型的消息。摘要也计入请求上限。若只剩一次机会，系统优先保留作答机会，必要时按完整轮次截断。
5. **保存与恢复**　SQLite 在同一事务中写入任务快照和事件序号，提交后经 WebSocket 通知页面。浏览器重连先读取最新快照，再接收后续事件。恢复页面不会重发审批或重新执行工具。

| 实现入口 | 职责 |
| --- | --- |
| [任务与审批接口](./backend/codepilot/app.py) · [事件存储](./backend/codepilot/store.py) | 任务状态、审批去重、断线恢复和取消 |
| [Agent 适配](./backend/codepilot/agent.py) · [模型适配](./backend/codepilot/providers.py) · [工具边界](./backend/codepilot/tools.py) | 在上游循环中接入网页审批、离线练习与 DeepSeek |
| [上游策略](./backend/vendor/minisweagent/context/) · [上下文适配](./backend/codepilot/context.py) · [离线对比](./backend/codepilot/comparison.py) | 选择消息、计入摘要请求、记录估算与实际用量 |
| [工作区](./backend/codepilot/workspaces.py) · [公开仓库导入](./backend/codepilot/github.py) · [文件浏览器](./frontend/src/ProjectView.vue) | 固定任务范围、限制只读工具、按行定位 |
| [回放样例](./evaluation/fixtures/) · [脱敏脚本](./evaluation/prepare_samples.py) | 保留轮次、动作、返回码与退出状态。仅接受两份已核对的历史输入 |
| [工作台](./frontend/src/App.vue) · [轮次详情](./frontend/src/TraceView.vue) · [连接管理](./frontend/src/useWorkbench.ts) | 切换任务、逐轮回放、审批和断线恢复 |
| [后端测试](./backend/tests/) · [浏览器测试](./frontend/e2e/) | 验证审批、取消、失败处理、密钥保护和布局 |

## 使用范围与数据保护

- 只监听 `127.0.0.1`，面向可信的本机单用户，一个任务库同时运行一个任务。请勿直接暴露到公网。
- 内置 [buggy_app](./examples/buggy_app/) 保留两个固定的练习文件。其他项目支持 `list_files`、`search_code` 和 `read_file`。勾选后只允许访问指定文件，最多 12 个。未勾选时范围为过滤后的可用文件。打开项目不会自动把源码交给模型。
- 常见源码和文档按 UTF-8 读取，单文件最多 512 KiB。忽略隐藏目录、常见依赖、密钥文件和链接。敏感内容检测可能误判或漏判。请在审批前自行核对文件，避免导入含机密的目录。模型不能修改文件、执行 Shell 或运行测试。
- 回放页中的命令、补丁和测试结果来自已有历史。回放只读。**真实验收**中 DeepSeek 用 3 次请求、2,525 个 Token 定位到第 16 行，详见 [实测记录](./docs/acceptance.md)。这是单个带缺陷注释的练习样例。
- 浏览器刷新可恢复待审批状态。后端进程退出后，未完成的任务在下次启动时标为中断，不自动续费重试。工作区路径、任务问题、审批反馈、工具结果、摘要和回答存入本机 SQLite。GitHub 快照保存在 `.state/imports/`。请勿分享 `.state/`。

<a id="manual"></a>
## 手动启动与验证

macOS / Linux 示例，建议在新的虚拟环境中运行。Windows 手动启动时，将 `.venv/bin/python` 换成 `.venv\Scripts\python.exe`。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
(cd frontend && npm ci --ignore-scripts && npm run build)
.venv/bin/python run.py --offline
```

以下测试不发起付费请求。浏览器测试会在 `127.0.0.1:18771` 启动使用临时数据库的独立服务，需要先完成前端构建。默认寻找本机 Chrome 或 Edge，也可通过 `CODEPILOT_BROWSER` 指定浏览器可执行文件，或在 `frontend` 目录执行 `npx playwright install chromium`。

```bash
.venv/bin/python -m pip install -r backend/requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python evaluation/compare_contexts.py
(cd frontend && npm run test:e2e)
```

## 上游与改造范围

基于 [mini-SWE-agent 3.1.0](https://github.com/SWE-agent/mini-swe-agent/tree/eea7bc9f9c5eed05a176203c4eb8734c95d26e1e) 的默认 Agent 循环与三种上下文策略开发。原样保留的上游文件集中在 [backend/vendor](./backend/vendor/ORIGIN.md)，随附 [MIT 许可与版权声明](./backend/vendor/LICENSE.md)。本项目实现了网页工作台、多工作区、逐项审批、受限工具、DeepSeek 适配、摘要预算与监控、离线对比和回归测试。
