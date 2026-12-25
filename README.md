# CodePilot AI

CodePilot 是一个在本机运行的只读代码 Agent。在浏览器中打开仓库，选定文件和模型，询问调用流程、排查报错，点击回答中的引用回到源码。每个项目有独立的对话列表。

![CodePilot 项目主页](./docs/project-home.png)

## 开始使用

需要 Python 3.10 或更高版本、Node.js 20.19+ 或 22.12+ 及 npm。Windows 在项目根目录打开 PowerShell 并运行以下命令。

```powershell
.\start.ps1
```

首次启动会安装依赖并构建页面。打开 [本机工作台](http://127.0.0.1:8765/)，选择本地文件夹或导入公开 GitHub 仓库。本地浏览和搜索无需密钥。

[启动与常见问题](./docs/quickstart.md) · [文件范围与上下文](./docs/context-workspaces.md) · [测试与验证](./docs/acceptance.md)

## 选择模型

支持 **DeepSeek、OpenAI、Anthropic Claude、通义千问、智谱 AI 和 Kimi**，每家提供两个型号。打开 **设置 → 模型服务**，添加对应的 API Key 并选择型号。也可以使用[环境变量](./docs/quickstart.md#连接模型)。Windows 支持按当前用户加密保存。

点击输入框下方的模型名切换本次提问的模型。默认模型可在设置中单独指定。切换服务商追问时，输入框会提供“仅发新问题”和“附上并发送”两个选项。每个问题的文件查询、摘要和最终回答都由选定的模型处理。

![模型服务与新对话默认模型](./docs/model-settings.png)

## 使用流程

直接描述问题，或点击“梳理项目”“排查报错”“代码审查”生成可编辑的草稿。快捷提问不会自动发送。

1. **找到相关代码**　点击右上角的“项目文件”或按 `Ctrl + Shift + F`。输入文件名即时筛选，按 Enter 搜索源码，点击行号定位。拖动分隔线可调整预览宽度。
2. **限定提问范围**　在输入框键入 `@` 搜索文件名或相对路径，也可以从文件栏勾选。每次最多选 12 个文件。也可以不选文件，按需确认助手提出的目录、搜索和读取请求。
3. **直接发送**　按 Enter 或点发送箭头。助手请求读取时，点“允许一次”只放行当前操作，点“本次都允许”可让它在本次问题的范围内继续查询。已指定文件时，也可以在发送前勾选“本次直接读取所选文件”。
4. **核对回答**　点击带行号的引用，查看当时读取的片段。选择“查看当前文件”可对照本地最新版本。
5. **继续追问**　同一项目内，下一次提问会附上上一轮问题与回答的末尾部分。可以新建对话从头开始，或搜索以前的问题。

![深色主题下预览项目源码并限定提问范围](./docs/source-preview.png)

## 权限和费用

- 服务只监听 `127.0.0.1`，适用于本机单用户。助手只能列目录、搜索代码和按行读取，不写文件、不启动 Shell、不执行仓库中的代码。
- 模型请求按厂商规则计费。默认每次提问最多 4 次请求，包含摘要。可在“设置 → 高级”调整，最多 12 次。点击输入框中的请求上限可查看单次输出上限。点“停止”立即结束任务，已经发出的请求可能仍会计费。
- 发送前请核对问题、文件范围和代码中是否有敏感信息。敏感路径和常见凭证检查只能降低误发风险，无法保证识别所有隐私数据。
- 项目路径、问题、获准读取的内容、摘要与回答保存在本机 `.state/workbench.sqlite3`。公开仓库的文本快照保存在 `.state/imports/`。请勿上传或分享 `.state/`。

## 实现与来源

前端使用 Vue 3、TypeScript 和 Vite，后端使用 FastAPI、WebSocket 和 SQLite。工作台基于 [mini-SWE-agent 3.1.0](https://github.com/SWE-agent/mini-swe-agent/tree/eea7bc9f9c5eed05a176203c4eb8734c95d26e1e) 的默认 Agent 循环与三种上下文策略开发，保留了[上游来源说明](./backend/vendor/ORIGIN.md)和 [MIT 许可](./backend/vendor/LICENSE.md)。

| 模块 | 职责 |
| --- | --- |
| [对话工作台](./frontend/src/App.vue) · [文件引用](./frontend/src/AskBox.vue) · [项目文件](./frontend/src/ProjectView.vue) | 切换项目、预览、提问与追问 |
| [模型目录](./backend/codepilot/catalog.py) · [协议转换](./backend/codepilot/protocols.py) · [模型选择](./frontend/src/ModelPicker.vue) | 绑定服务商和型号，处理不同厂商的工具调用格式 |
| [对话同步](./frontend/src/useWorkbench.ts) · [运行记录](./backend/codepilot/store.py) | 保存状态、断线恢复、避免重复执行 |
| [Agent](./backend/codepilot/agent.py) · [模型适配](./backend/codepilot/providers.py) | 限制访问范围、处理用户反馈和异常回复 |
| [工作区](./backend/codepilot/workspaces.py) · [GitHub 导入](./backend/codepilot/github.py) | 过滤文件、固定可用范围、执行只读查询 |
| [上下文管理](./backend/codepilot/context.py) · [用量面板](./frontend/src/ContextDialog.vue) | 智能压缩、历史截断、全量保留和统计 |
