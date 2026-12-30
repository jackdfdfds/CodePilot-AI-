# 启动后，智能检索按钮为什么不显示？

先打开本地项目，在 **项目文件** 输入至少两个非空白字符。搜索框为空时不显示搜索选项。输入后仍只有“精确搜索”时，检查页面连接的服务。当前工作区按服务返回的 `smart_search` 决定是否显示智能检索按钮。缺少本机 BGE 模型时，按钮仍可用，搜索可能改用关键词。

## 怎样确认当前版本？

在 [Windows 启动说明](../quickstart.md#windows) 所述的仓库根目录运行 `.\start.ps1`。只验证本地搜索可用 `.\start.ps1 -Offline`。首次安装依赖仍可能需要联网，离线开关会禁用厂商模型和密钥更改。其他系统见 [macOS 和 Linux](../quickstart.md#macos-和-linux)。

服务启动后，在另一个 PowerShell 窗口检查页面实际使用的端口。下例只显示四个字段。完整响应还包含工作区和对话列表，请勿公开。

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8765/api/bootstrap' |
    Select-Object -Property version, smart_search, unified_tasks, offline
```

| 看到什么 | 下一步 |
| --- | --- |
| `version` 仍为旧版，或缺少 `smart_search` | 核对端口和[工作区版本](index.md#版本与证据)。如需沿用任务库，等任务结束后在原终端正常停止旧服务，再从目标仓库启动、刷新页面。 |
| `smart_search=True`，输入后仍无按钮 | 检查浏览器地址和前端构建。Windows 下可按[快速开始](../quickstart.md#windows)重新构建。使用 Vite 开发服务器时，[代理配置](../../frontend/vite.config.ts)默认把 `/api` 转到 8765，另起后端端口不会自动更新此配置。 |
| `offline=True`，本地搜索可用但无法发送问答 | 这是离线模式的预期行为。需要问答时，按[连接模型](../quickstart.md#连接模型)正常启动并配置服务商。 |
| 找不到问答、修改切换按钮 | 新版只有一个输入框。本机项目且 `unified_tasks=True` 时可以直接描述修改。公开仓库或缺少该字段的旧服务只支持问答。详见[当前任务类型](agent.md#读取授权和追问)。 |
| 能审查补丁却找不到“验证补丁” | 核对前后端均为 V5，打开本地项目的待审查修改。旧版仅有“未运行测试”。[离线演示](../quickstart.md#验证补丁)使用独立样例和任务库。 |
| 有按钮，结果提示改用关键词或精确搜索 | 这时检查搜索响应的 `engine` 和 `warning`，见[两种降级路径](retrieval.md#排障顺序)。`smart_search=True` 只说明后端提供该接口。 |
| 启动时报“无法独占任务库” | [store.py](../../backend/codepilot/store.py) 的 `single_runner` 按数据库加锁。换端口仍会争用同一任务库。并行调试要同时使用独立的 `CODEPILOT_DB` 和空闲端口，见[并行启动说明](../quickstart.md#准备本机-bge)。 |

## 哪段代码决定按钮是否出现？

1. [start.ps1](../../start.ps1) 检查依赖和前端构建，再调用 [run.py](../../run.py) 的 `main`。直接运行后者通常需要已有的 `frontend/dist/index.html`。`--api-only` 会跳过入口文件检查。
2. [app.py](../../backend/codepilot/app.py) 的 `create_app` 注册 `GET /api/bootstrap`。其中 `bootstrap` 返回后端版本、检索能力和统一入口支持情况，`offline` 来自 [Catalog.public](../../backend/codepilot/catalog.py)。
3. [useWorkbench.ts](../../frontend/src/useWorkbench.ts) 的 `connect` 读取启动信息。[App.vue](../../frontend/src/App.vue) 将 `setup?.smart_search` 转为布尔值传给 [ProjectView.vue](../../frontend/src/ProjectView.vue)。`modes` 决定按钮列表，回车始终触发精确搜索。

## 如何复核？

- [test_catalog.py](../../backend/tests/test_catalog.py) 的 `test_offline_disables_env_and_configuration` 验证离线时不能配置密钥或创建模型任务。[test_workbench.py](../../backend/tests/test_workbench.py) 的 `test_second_server_cannot_interrupt_existing_approval` 验证第二个实例不能接管正在等待审批的任务库。
- [浏览器用例](../../frontend/e2e/workbench.spec.ts)“旧版服务加载新页面仍可筛选文件和精确搜索，不发送旧接口不支持的字段”模拟缺少能力字段的旧服务，检查按钮隐藏、搜索请求只包含 `query`，且发送任务使用 `ask`。它不能说明本机现在运行着哪个版本。

[返回索引](index.md) · [智能检索与引用](retrieval.md) · [复测步骤](verification.md)
