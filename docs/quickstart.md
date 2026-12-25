# 启动 CodePilot

## Windows

在仓库根目录打开 PowerShell。首次启动需要 Python、Node.js、npm 和可用的网络。建议使用 Python 3.10+ 和 Node.js 22.12+。

```powershell
.\start.ps1
```

当终端出现服务地址，打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。保持终端运行，结束时按 Ctrl + C。若本机的 PowerShell 执行策略禁止直接运行脚本，可以用 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start.ps1` 仅为这次启动运行已核对的本地脚本。

- 不要将密钥写入仓库、问题或截图。未配置密钥时，可以打开项目、搜索、预览文件和查看已有对话。
- 更新仓库后再次运行启动脚本，检测到源文件更新时会重新构建前端。需要重新安装依赖和构建时用 `.\start.ps1 -Rebuild`。
- 端口被其他应用占用时，可用 `.\start.ps1 -Port 8766`，然后打开 [备用地址](http://127.0.0.1:8766/)。同一任务库只能由一个进程管理。

## macOS 和 Linux

在项目根目录运行以下命令。若安装了模型密钥，请确保只让后端进程读取它。

```bash
python3 -m venv .venv
(
  unset DEEPSEEK_API_KEY OPENAI_API_KEY ANTHROPIC_API_KEY DASHSCOPE_API_KEY ZHIPUAI_API_KEY MOONSHOT_API_KEY
  .venv/bin/python -m pip install -r backend/requirements.txt
  cd frontend
  npm ci --ignore-scripts --no-audit --no-fund
  npm run build
)
.venv/bin/python run.py
```

## 连接模型

在工作台点 **设置 → 模型服务**。尚未打开项目时，点右上角齿轮。打开项目后，入口在侧栏底部，输入框的模型菜单里也有“管理模型”。

1. 选择服务商，点击“获取 API Key”可前往对应的官方控制台。请核对账户、服务商和区域。
2. 输入 API Key，选择型号，再点“保存并使用模型”。在未打开项目的首页可以直接保存为默认模型。保存只更新本地配置，不会自动发起推理请求。
3. 点输入框下方的模型名切换当前提问的型号。选择“新对话默认模型”可以更改此浏览器以后新建对话的默认值。历史回答旁保留当时的模型名。

| 服务商 | 支持的型号 | 环境变量 |
| --- | --- | --- |
| [DeepSeek](https://platform.deepseek.com/api_keys) | DeepSeek Flash、DeepSeek V4 Pro | `DEEPSEEK_API_KEY` |
| [OpenAI](https://platform.openai.com/api-keys) | GPT-5.4 mini、GPT-5.4 | `OPENAI_API_KEY` |
| [Anthropic](https://platform.claude.com/keys/api-keys) | Claude Sonnet 4.6、Claude Haiku 4.5 | `ANTHROPIC_API_KEY` |
| [通义千问](https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key) | Qwen Plus、Qwen Flash，使用阿里云百炼北京地域 | `DASHSCOPE_API_KEY` |
| [智谱 AI](https://bigmodel.cn/usercenter/proj-mgmt/apikeys) | GLM-4.7、GLM-4.7 Flash | `ZHIPUAI_API_KEY` |
| [Kimi](https://platform.kimi.com/console/api-keys) | Kimi K3、Kimi K3.1 Pro | `MOONSHOT_API_KEY` |

- **本次服务**　在界面添加的密钥默认只留在本地服务内存中。关闭网页不影响服务，服务退出后需要重新填写。
- **加密保存**　在 Windows 勾选“在此电脑加密保存”后，密钥由当前用户的 Windows DPAPI 加密，和任务库分开保存。可以在对应服务商下更换或移除。移除本地密钥不会注销厂商账户中的密钥。
- **环境变量**　可以在启动前为所需服务设置表中变量。启动进程的环境变量优先，界面仅显示变量名。如需修改，请更新系统设置，打开新终端再启动。macOS 和 Linux 需要长期配置时可使用此方式。
- **密钥重复**　同一把密钥配置给多家服务商时，工作台会停用冲突的环境配置。旧版已有 DeepSeek 回答的任务库会保留原 DeepSeek 入口。请给其余服务商单独添加自己的密钥，或修正环境变量后重新启动。
- **暂停调用**　Windows 使用 `.\start.ps1 -Offline`，其他平台使用 `.venv/bin/python run.py --offline`。这会禁用模型调用与密钥更改。手动导入公开仓库仍需要连接 GitHub。

“已配置”表示本机有密钥。模型权限、余额、地域和服务可用性由厂商决定。密钥无需粘贴到提问框。任务运行或等待确认期间无法更改密钥。

## 打开项目

在首页选择本地文件夹，或填写公开 GitHub 仓库首页地址。已打开项目时，可以点击侧栏的项目名切换，或用“工作区”右侧的加号添加项目。窄屏下，点顶部的项目名即可切换。文件夹选择器依赖 Tk，系统未安装时可直接粘贴本机文件夹的绝对路径。

首次使用默认深色，点侧栏底部的太阳或月亮切换主题。尚未打开项目时，主题按钮在页面右上角。浏览器会记住选择。

点击标题上方的波形可暂停或恢复动画。启用系统的“减少动态效果”时，波形默认静止，点击即可播放。

| 需要做的事 | 操作 |
| --- | --- |
| 切换模型 | 点输入框下方的模型名，选已配置的型号。可用方向键和 Enter，Esc 返回 |
| 改变摘要或请求上限 | 点“设置 → 高级”，选择参数后点“保存设置” |
| 定位某个函数 | 在“项目文件”中输入函数名，按 Enter 后点行号 |
| 边提问边选文件 | 键入 `@` 后继续输入文件名或相对路径，点选候选项。文件会显示在问题上方，最多 12 个 |
| 从文件栏选择 | 点回形针，勾选文件并点“完成”。发送前核对相对路径，点文件标签可移除 |
| 调整源码预览 | 在桌面端拖动分隔线，双击恢复默认宽度。键盘聚焦分隔线后可用左右方向键调整，Enter 复位 |
| 快速起草问题 | 选择“梳理项目”“排查报错”或“代码审查”，按需补充信息，再确认发送 |
| 减少逐次确认 | 勾选“本次允许直接读取所选文件”，仅限已选范围和当前问题 |
| 核对助手的引用 | 点回答中的文件及行号，再点“查看当前文件”对比 |
| 继续未完成的长回复 | 点击“继续回答”，必要时调整问题，再确认发送 |
| 看请求次数和用量 | 在回答上方点击 Token 用量，或使用顶部的仪表图标 |
| 找回旧版未绑定项目的记录 | 打开“搜索对话”，选择“已归档” |

| 快捷键 | 操作 |
| --- | --- |
| Enter / Shift + Enter | 打开发送确认 / 换行 |
| ↑ / ↓，Enter 或 Tab | 在 `@` 候选中移动、选中文件。选中时不会发送问题 |
| Ctrl + Shift + F | 打开项目文件并定位到搜索框 |
| Ctrl + K | 新建对话 |
| Ctrl + P | 搜索项目名或问题标题 |
| Ctrl + B | 展开或收起侧栏 |
| Esc | 关闭文件候选、弹窗或面板 |

macOS 可用 Command 替代 Ctrl。长回答打开时会定位到首段，向上阅读时可点下箭头回到最新消息。文件选择按项目和对话在当前标签页保存，刷新可恢复。未发送的文字草稿只在页面内保留，刷新前请先复制重要内容。

## 遇到问题

- **模型不可用**　检查“设置 → 模型服务”中对应的密钥、厂商区域与型号权限。HTTP 401 通常与密钥有关，403 可能是权限或地域限制，429 可能是频率或额度限制。不会自动换到另一家发送。
- **旧对话显示 deepseek-chat**　旧记录保留原型号。新版使用 DeepSeek Flash 作为 DeepSeek 默认选项，也可在输入框中改选。
- **显示重连中**　先检查本地服务。断线恢复后会重新读取任务状态，不必重复发送。若服务已经退出，重启时未完成的任务标为中断。
- **文件不见了**　刷新项目文件，检查文件名、大小、格式和访问权限。文件被改名时，需手动移除失效的选择。
- **回复不完整**　达到输出上限时会保留已经收到的可用文字。网络错误、被过滤的内容或不完整的工具调用可能没有可展示的回答。可缩小问题后重新发送。
- **提示已有任务在运行**　点击“返回当前对话”处理待确认操作，或停止当前任务。关闭网页不会主动停止后端任务。

[返回项目首页](../README.md) · [查看访问范围和费用说明](./context-workspaces.md)
