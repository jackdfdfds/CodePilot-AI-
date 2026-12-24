# CodePilot AI

一个运行在本机的代码 Agent 工作台。你可以看清模型每轮打算做什么，在读取文件前逐项同意或拒绝，刷新页面后接着审批。

**V1.0** · Vue 3 / TypeScript / Element Plus · FastAPI / WebSocket / SQLite · mini-SWE-agent / DeepSeek

[47 秒操作录屏](./docs/demo.mp4)　·　[一页启动指南](./docs/quickstart.md)　·　[验收记录与失败案例](./docs/acceptance.md)

![工作台展示离线修复回放第 5 轮的四项测试，逐项对比修复前后的结果](./docs/workbench.png)

## 第一次运行

在 Windows 上准备 Python 3.10 或 3.11、Node.js 22.12+ 和 npm。首次启动会创建虚拟环境、安装依赖并构建前端。

```powershell
git clone https://github.com/jackdfdfds/CodePilot-AI-.git codepilot-ai
Set-Location codepilot-ai
.\start.ps1 -Offline
```

打开 [本机工作台](http://127.0.0.1:8765/)。先点 **新建任务 → 离线审批练习**，同意浏览目录，拒绝读取实现文件，只批准测试文件。观察最终摘要能看到哪些信息。整个练习无需密钥。

| 入口 | 可以观察什么 | 外部模型请求 |
| --- | --- | --- |
| 区间解析修复 | 6 轮预设回复。第 3 轮出现格式错误，第 5 轮复测从 2/4 变为 4/4，第 6 轮提交 | 无 |
| 项目文件分析 | 已脱敏的 DeepSeek 历史记录。8 轮、9 个动作。第 6、7 轮查询结果为空，末尾缺少退出状态 | 无 |
| 离线审批练习 | 走真实审批流程，预设模型根据读取和拒绝情况返回摘要 | 无 |
| DeepSeek 分析 | 真实模型提出只读动作，用户逐项审批，模型根据获准内容回答 | 需单独确认，按量计费，每任务最多 4 次 |

真实模式需在后端环境设置 `DEEPSEEK_API_KEY`，然后使用 `.\start.ps1` 启动。每次分析前，页面会显示发送范围。密钥无需粘贴到网页。已有密钥时也可用 `-Offline` 禁用真实模型。

## 一轮请求如何变成可控的动作

1. **提出请求**　页面用请求编号创建任务。后台复用 mini-SWE-agent 的主循环，一轮回复可以包含多个工具动作，也可以直接给出结论。
2. **逐个审批**　后端先检查工具和参数，再将具体动作置为待审批。每次同意只对应一个动作。拒绝会保留反馈，取消会阻止派发后续动作。
3. **执行与反馈**　只读工具校验文件名、文件类型和内容指纹。已批准的结果随下一轮请求交给模型，页面同步展示结果和已知的 Token 用量。
4. **保存与恢复**　SQLite 在同一事务中写入任务快照和事件序号，提交后经 WebSocket 通知页面。浏览器重连先读取最新快照，再接收后续事件。恢复页面不会重发审批或重新执行工具。

| 实现入口 | 职责 |
| --- | --- |
| [任务与审批接口](./backend/codepilot/app.py) · [事件存储](./backend/codepilot/store.py) | 任务状态、审批去重、断线恢复和取消 |
| [Agent 适配](./backend/codepilot/agent.py) · [模型适配](./backend/codepilot/providers.py) · [工具边界](./backend/codepilot/tools.py) | 在上游循环中接入网页审批、离线练习与 DeepSeek |
| [回放样例](./evaluation/fixtures/) · [脱敏脚本](./evaluation/prepare_samples.py) | 保留轮次、动作、返回码与退出状态。仅接受两份已核对的历史输入 |
| [工作台](./frontend/src/App.vue) · [轮次详情](./frontend/src/TraceView.vue) · [连接管理](./frontend/src/useWorkbench.ts) | 切换任务、逐轮回放、审批和断线恢复 |
| [后端测试](./backend/tests/) · [浏览器测试](./frontend/e2e/) | 验证审批、取消、失败处理、密钥保护和布局 |

## V1 的能力边界

- 只监听 `127.0.0.1`，面向可信的本机单用户，一个任务库同时运行一个任务。请勿直接暴露到公网。
- 实时任务只开放 `list_files` 和 `read_file`，范围限于 [两个练习文件](./examples/buggy_app/)。练习代码故意保留右端点缺陷。当前版本不允许模型运行 Shell、修改文件或执行测试。
- 回放页中的命令、补丁和测试结果来自已有历史。回放只读。**真实验收**中 DeepSeek 用 3 次请求、2,525 个 Token 定位到第 16 行，详见 [实测记录](./docs/acceptance.md)。这是单个带缺陷注释的练习样例。
- 浏览器刷新可恢复待审批状态。后端进程退出后，未完成的任务在下次启动时标为中断，不自动续费重试。任务问题、反馈、已读取的内容和回答保存在本地 `.state/`，请勿将这个目录对外分享。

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
(cd frontend && npm run test:e2e)
```

## 上游与改造范围

基于 [mini-SWE-agent 3.1.0](https://github.com/SWE-agent/mini-swe-agent/tree/eea7bc9f9c5eed05a176203c4eb8734c95d26e1e) 的默认 Agent 循环与上下文接口开发。原样保留的上游文件集中在 [backend/vendor](./backend/vendor/ORIGIN.md)，随附 [MIT 许可与版权声明](./backend/vendor/LICENSE.md)。网页工作台、任务服务、人工审批、受限工具、DeepSeek 适配器、轨迹整理和测试由本项目实现。
