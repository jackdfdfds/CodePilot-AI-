# CodePilot AI 1.2 验证记录

本版使用独立 SQLite 数据库、临时项目和本机 Chrome 验证。模型请求由测试进程内的 HTTP 响应替身接收，测试不会使用真实密钥。下列结果验证应用行为，不能用于推断模型回答的正确率、真实延迟或节省的费用。

| 检查 | 结果 | 覆盖内容 |
| --- | --- | --- |
| 后端测试 | 59 项通过 | 文件访问范围、同源检查、拒绝和取消、断线事件、并发确认、历史兼容、追问、回复截断、摘要预算 |
| 浏览器测试 | 20 项通过 | 项目切换、快捷草稿、`@` 引用、同名文件与上限、源码定位、读取确认、追问、断线恢复、长回答、归档、波形动画、明暗主题、分屏与窄屏布局 |
| 生产构建 | 通过 | Vue 和 TypeScript 类型检查、Vite 构建，发布文件与浏览器测试用文件一致 |
| 代码检查 | 通过 | Ruff 和 Prettier |

## 复现检查

Windows 在项目根目录打开新的 PowerShell。以下命令只在当前会话清空模型密钥。首次运行浏览器检查前需要安装 Chrome 或 Edge，也可以通过 `CODEPILOT_BROWSER` 指定兼容浏览器的可执行文件。

```powershell
$env:DEEPSEEK_API_KEY = $null
$env:PYTHONUTF8 = "1"
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\ruff.exe check backend/codepilot backend/tests run.py
.\.venv\Scripts\ruff.exe format --check backend/codepilot backend/tests run.py
$testRoot = Join-Path $PWD (".state/qa-" + [guid]::NewGuid().ToString("N"))
if (Test-Path -LiteralPath $testRoot) { throw "需要新的测试目录" }
.\.venv\Scripts\python.exe -B -m pytest -q -W error --basetemp $testRoot
Set-Location frontend
npm.cmd ci --ignore-scripts --no-audit --no-fund
npm.cmd exec -- prettier --check src e2e *.ts index.html
npm.cmd run build
npm.cmd run test:e2e
```

浏览器测试启动独立的 `127.0.0.1:18771` 实例。测试服务从 `backend/tests/browser_server.py` 启动，模型与 GitHub 下载均在进程内拦截。后端测试需在可创建硬链接的本地文件系统运行。Windows 的默认临时目录通常在受限的 AppData 下，因此上面的命令为每次测试指定全新目录。不要把 `--basetemp` 指向已有项目或任务目录，pytest 会清空指定位置。

## 重点场景

- **编辑与引用**　快捷提问只填入草稿。测试中文输入法合成时的回车、键盘选择、同名文件、12 个文件上限、取消确认和追问时的授权状态。
- **首页动效**　验证波形随时间变化，暂停、恢复和弹窗遮挡不改变输入内容，系统开启“减少动态效果”时自动暂停。
- **窗口变化**　检查 320 至 1280 像素宽的布局，验证拖动和重置文件栏、切换小屏后阅读位置与“回到最新消息”按钮。
- **重复操作**　并发发送多个相同批准请求，只执行一次。刷新、断线和重连不会重复读取。
- **授权边界**　只选文件 A 时，模型无法读取未选的文件 B。追问不会继承上次读取授权，跨项目引用上次回答会被拒绝。
- **内容变化**　用户选择文件后，若文件在等待确认期间被替换，停止读取。回答里的引用仍保留原片段。
- **上下文处理**　验证触发摘要、截断完整轮次、无需移除历史和最后一次请求保留给回答四种情况。从模型报告读取用量，缺失时只用估算值做输入选择。
- **回答中断**　收到长度上限信号和可安全展示的文本后，保留已收到的回答。未完成的工具调用不会执行，未完成的摘要不会使用。
- **历史兼容**　保留先前的真实问答。无关联项目的旧记录可从“搜索对话 → 已归档”打开。旧版预置数据不再作为任务提供。

截图取自打开公开仓库快照后的工作台，输入区中的问题尚未发送。上一个版本的[历史验收记录](https://github.com/jackdfdfds/CodePilot-AI-/blob/de187086d9713342ef73b0b8d66f825b55d5ce9f/docs/acceptance.md)包含早期真实模型测试，未计入本版测试结果。

[返回项目首页](../README.md)
