# CodePilot AI 1.5 验证记录

本版使用独立 SQLite 数据库、临时项目和本机 Chrome 验证。模型请求由测试进程内的 HTTP 响应替身接收，测试不会使用真实密钥。下列结果验证应用行为，不能用于推断模型回答的正确率、真实延迟或节省的费用。

| 检查 | 结果 | 覆盖内容 |
| --- | --- | --- |
| 后端测试 | 107 项通过 | 6 家服务商的 12 个型号、Windows 加密存储、文件访问范围、同源检查、目录授权与分段、对话删除和分支恢复、拒绝和取消、断线事件、并发确认、本次读取授权、历史兼容、追问、回复截断、摘要预算 |
| 浏览器测试 | 42 项通过 | 密钥管理、切换模型、跨厂商追问、项目切换、对话删除与撤销、Markdown 和 JSON 阅读、按项目与服务商记忆读取偏好、快捷草稿、`@` 引用、同名文件与上限、源码定位、直接发送、单次或整次提问授权、追问、断线恢复、长回答、归档、波形动画、明暗主题、分屏与窄屏布局 |
| 生产构建 | 通过 | Vue 和 TypeScript 类型检查、Vite 构建，发布文件与浏览器测试用文件一致 |
| 代码检查 | 通过 | Ruff 和 Prettier |

## 复现检查

Windows 在项目根目录打开新的 PowerShell。以下命令只在当前会话清空模型密钥。首次运行浏览器检查前需要安装 Chrome 或 Edge，也可以通过 `CODEPILOT_BROWSER` 指定兼容浏览器的可执行文件。

```powershell
foreach ($name in @('DEEPSEEK_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'DASHSCOPE_API_KEY', 'ZHIPUAI_API_KEY', 'MOONSHOT_API_KEY')) {
    [Environment]::SetEnvironmentVariable($name, $null, 'Process')
}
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

- **模型路由**　逐个型号校验目标地址、请求参数和认证头，覆盖读取、摘要与最终回答。验证 Claude 并行工具的结果合并、Kimi 的任务内续接、未知型号拦截以及重定向拒绝。
- **密钥管理**　用临时数据检查环境变量冲突、认证失败后的更换与恢复、Windows 加密保存、重启读取、替换、跨厂商文件调换与移除。浏览器核对返回值、任务请求和本地存储均不含测试密钥。
- **跨厂商追问**　分别测试独立发送和附带上轮问答，未经选择不会向其他服务商发送历史。服务端校验跨厂商许可，原始操作及授权不会带入下一次提问。旧任务仍显示原始厂商和型号。
- **编辑与引用**　快捷提问只填入草稿。测试中文输入法合成时的回车、键盘选择、同名文件、12 个文件或目录的上限、发送失败保留草稿和追问时的授权状态。
- **对话管理**　删除整段问答、保留其他分支共用上文、按不同顺序撤销、到期清除事件、停止后立即删除。验证多标签同步、长标题窄屏布局和双击保护。
- **文件阅读**　测试长文档、代码块复制、表格、任务清单、章节大纲、相对路径、配图、原文定位与返回位置。检查 JSON 大整数、转义、跨行高亮和长文件分段。
- **目录提问**　在一个有 14 个文件的子目录中组合查询。检查目录前缀隔离、普通拼写错误和过长行范围的处理。验证询问与自动读取之间的切换，跨服务商或项目不会共用设置。
- **首页动效**　验证波形随时间变化，暂停、恢复和弹窗遮挡不改变输入内容，系统开启“减少动态效果”时自动暂停。
- **窗口变化**　检查 320 至 1440 像素宽的布局，验证拖动和重置文件栏、切换小屏后阅读位置与“回到最新消息”按钮。
- **重复操作**　Enter 或双击发送只创建一个任务，发送期间切换项目不丢草稿。并发提交相同授权只执行一次，刷新、断线和重连不会重复读取。
- **授权边界**　一次授权可连续列目录、搜索和读取。拒绝过的文件仍会被排除，已处理的“允许一次”不能被重放为“本次都允许”。只选文件 A 时，模型无法读取未选的文件 B。追问不会继承上次临时读取授权，跨项目引用上次回答会被拒绝。
- **内容变化**　用户选择文件后，若文件在等待确认期间被替换，停止读取。回答里的引用仍保留原片段。
- **上下文处理**　验证触发摘要、截断完整轮次、无需移除历史和最后一次请求保留给回答四种情况。从模型报告读取用量，缺失时只用估算值做输入选择。
- **回答中断**　收到长度上限信号和可安全展示的文本后，保留已收到的回答。未完成的工具调用不会执行，未完成的摘要不会使用。
- **历史兼容**　保留先前的真实问答。无关联项目的旧记录可从“搜索对话 → 已归档”打开。旧版预置数据不再作为任务提供。

截图取自独立测试服务打开本地 CodePilot 仓库后的工作台，输入区中的问题尚未发送。“已配置”使用测试凭据。旧版的[历史验收记录](https://github.com/jackdfdfds/CodePilot-AI-/blob/de187086d9713342ef73b0b8d66f825b55d5ce9f/docs/acceptance.md)包含早期真实模型测试，未计入本版测试结果。

[返回项目首页](../README.md)
