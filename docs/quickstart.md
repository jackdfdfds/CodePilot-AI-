# CodePilot AI 一页上手指南

**第一次建议用离线模式。** 两段历史回放和审批练习都可以免费体验。首次安装需要联网下载依赖，安装好后可以断网使用。

## 1　启动

Windows 需要 Python 3.10 或 3.11、Node.js 22.12+ 和 npm。已有项目时，直接在项目根目录打开 PowerShell，执行最后一行。

```powershell
git clone https://github.com/jackdfdfds/CodePilot-AI-.git codepilot-ai
Set-Location codepilot-ai
.\start.ps1 -Offline
```

看到服务启动提示后，打开 [http://127.0.0.1:8765](http://127.0.0.1:8765/)。保留终端窗口，按 `Ctrl+C` 关闭服务。关闭网页不会停止正在等待审批的任务。

## 2　用三次点击看懂一次修复

打开 [区间解析修复](http://127.0.0.1:8765/?run=sample-repair)，依次点击 **第 1、3、5 轮**。第一次测试有两项失败，第 3 轮的回复缺少有效动作，第 5 轮的表格展示了修复前后的结果。第 6 轮仅记录提交。按左右方向键可以切换轮次。

打开 [项目文件分析](http://127.0.0.1:8765/?run=sample-analysis)，在第 2 轮切换两个文件，再对照第 7、8 轮。两轮返回码都是 0，只有第 8 轮拿到了目录清单。历史命令在这里仅供查看。

## 3　亲自控制 Agent

1. 点 **新建任务 → 离线审批练习 → 开始练习**，同意浏览目录。
2. 看到 `range_parser.py` 后，点击 **拒绝**，填入“只看测试”，再点 **确认拒绝**。
3. 刷新页面。待审批项应为 `test_range_parser.py`。点 **同意执行**，查看只包含获准内容的预设摘要。
4. 另开一次练习，批准浏览目录后点 **停止任务 → 确认停止**。目录清单仍可查看，两个文件都没有被读取。

## 4　可选的真实分析

先停止离线服务。若后端环境已配置 `DEEPSEEK_API_KEY`，执行 `.\start.ps1`。要临时输入密钥，可在 PowerShell 中运行下面两行，输入框不会显示明文。

```powershell
$env:DEEPSEEK_API_KEY = (Get-Credential -UserName 'DeepSeek' -Message '在密码栏输入 API Key').GetNetworkCredential().Password
try { .\start.ps1 } finally { $env:DEEPSEEK_API_KEY = $null }
```

点 **新建任务 → DeepSeek 分析**，核对问题、发送范围和计费提示，勾选同意后开始。每个任务最多 4 次模型请求。模型会收到问题、工具说明、审批反馈和已授权的读取结果。不要在问题或反馈中填写密钥。记录保存在本机 `.state/workbench.sqlite3`，包含任务文本和已读内容。

**常见问题**　依赖缺失或更新源码后，运行 `.\start.ps1 -Offline -Rebuild`。仅端口被其他程序占用时可改用 `-Port 8766`。同一任务库一次只开一个服务。重启服务会把上次未完成的任务标为中断，需重新创建。其他系统见 [手动启动](../README.md#manual)。
