# CodePilot AI

CodePilot 是一个在本机运行的代码 Agent。用 **问答** 理解仓库、排查报错，点回答中的引用跳到源码。切到 **修改** 后，Agent 可以生成跨文件补丁。你可以在对话旁审查差异，一键应用、丢弃或撤销。

![在对话右侧审查三个文件的修改、增删行和风险提示](./docs/patch-review.png)

## 开始使用

需要 Python 3.10 或更高版本、Node.js 20.19+ 或 22.12+ 及 npm。Windows 在项目根目录打开 PowerShell 并运行以下命令。

```powershell
.\start.ps1
```

首次启动会安装依赖并构建页面。打开 [本机工作台](http://127.0.0.1:8765/)，选择本地文件夹或导入公开 GitHub 仓库。本地浏览和搜索无需密钥。

[启动与常见问题](./docs/quickstart.md) · [审查修改](./docs/quickstart.md#审查修改) · [文件范围与上下文](./docs/context-workspaces.md) · [测试与验证](./docs/acceptance.md)

## 让 Agent 修改本地代码

1. 打开本地项目，点输入框下方的 **修改**。用 `@` 选择相关文件或目录，描述预期行为。例如“修复区间解析器漏掉右端点的问题。保留原有异常处理，不要改测试。”
2. 发送后按需允许读取。Agent 在临时副本里生成提案，回答下方显示文件数量和增删行数。点卡片进入审查，选择文件查看差异。放大面板可并排查看。
3. 点 **应用修改** 将整批文件写回项目，或点 **丢弃** 结束审查。应用后可以 **撤销修改**。若目标文件已经改变，工作台会暂停操作，点 **对比本地** 可以核对差异。
4. 按 `Ctrl + P`，选 **变更记录**，输入项目名或问题标题，即可找回当时的回答、补丁和处理状态。

默认使用问答模式。公开 GitHub 快照只支持阅读和问答。V2.0 不执行仓库脚本或自动运行测试，应用修改前请检查 diff 并自行验证。

![展开右栏后并排核对修改前后的代码](./docs/patch-split.png)

## 选择模型

支持 **DeepSeek、OpenAI、Anthropic Claude、通义千问、智谱 AI 和 Kimi**，每家提供两个型号。打开 **设置 → 模型服务**，添加对应的 API Key 并选择型号。也可以使用[环境变量](./docs/quickstart.md#连接模型)。Windows 支持按当前用户加密保存。

点击输入框下方的模型名切换本次提问的模型。默认模型可在设置中单独指定。切换服务商追问时，输入框会提供“仅发新问题”和“附上并发送”两个选项。每个问题的文件查询、摘要和最终回答都由选定的模型处理。

![模型服务与新对话默认模型](./docs/model-settings.png)

## 使用流程

1. **阅读项目文件**　点击右上角的“项目文件”或按 `Ctrl + Shift + F`。输入文件名筛选，按 Enter 搜索代码，点行号定位。桌面端常规源码默认用 Monaco 显示，支持换行和 `Ctrl + G` 跳转。Markdown 默认排版显示，点“大纲”跳转章节，点“源码”查看原文。JSON 可在格式化视图和原文之间切换。
2. **限定提问范围**　在输入框键入 `@` 后输入相对路径，或勾选文件树中的文件和目录。一次最多选 12 项，目录包括子目录。要了解某个模块，可以选中 `src/api/`，再问“请求从哪里进入，最终在哪一层写入数据？”。
3. **选择读取方式**　默认在读取前询问。点“允许一次”或“本次都允许”就会继续。常用项目可以在输入框下方点 **读取前询问 → 自动读取**。浏览器会按项目和服务商记住选择。选定文件或目录后，Agent 只能在所选范围内查询。
4. **边生成边阅读**　按 Enter 发送，模型返回的文字会逐段显示。向上翻或选中文字时暂停自动滚动，点下箭头回到最新位置。生成时可以先写追问，点输入框右下角的方块可停止并保留已收到的正文。
5. **核对回答**　点回答底部的文件名，在右栏阅读当前文件。点正文中的行号引用，如 `app.py:46-60`，可定位并高亮整段。点其他文件直接切换，按 `Esc` 返回对话。要核对回答时的原文，点右栏下方的“读取片段”。
6. **管理对话**　从“最近对话”继续，或按 `Ctrl + P` 搜索历史。鼠标移到已结束的对话，点击右侧垃圾桶即可删除整段对话。连续删除时只显示一条提示，点“全部撤销”即可恢复提示中统计的对话。手机上直接显示删除按钮。

![生成回答时可以起草追问，侧栏内可一次撤销连续删除的对话](./docs/streaming-answer.png)

![浅色主题下阅读 Markdown 文档](./docs/markdown-preview.png)

![点击回答中的行号引用，左侧继续追问，右侧高亮对应源码](./docs/reference-reader.png)

## 权限和费用

- 服务只监听 `127.0.0.1`，适用于本机单用户。问答模式只能列目录、搜索代码和按行读取。修改模式额外允许提交一份待审查的提案。只有用户主动应用或撤销才会改动本地项目，自动读取不会自动应用。
- 开启自动读取后，助手会按需向当前服务商提交目录、搜索结果和文件片段。未选择范围时可以查询整个项目内的可用文件。随时可以切回“读取前询问”，下次发送时生效。
- 模型请求按厂商规则计费。默认每次提问最多 4 次请求，包含摘要。可在“设置 → 高级”调整，最多 12 次。点击输入框中的请求上限可查看单次输出上限。点“停止”立即结束任务，已经发出的请求可能仍会计费。
- 发送前请核对问题、文件范围和代码中是否有敏感信息。敏感路径和常见凭证检查只能降低误发风险，无法保证识别所有隐私数据。
- 项目路径、问题、获准读取的内容、摘要与回答保存在本机 `.state/workbench.sqlite3`。补丁会额外保存受影响文件修改前后的完整文本，便于审查、检测冲突和撤销。公开仓库的文本快照保存在 `.state/imports/`。请勿上传或分享 `.state/`。

## 实现与来源

前端使用 Vue 3、TypeScript、Vite 和 Monaco Editor，后端使用 FastAPI、WebSocket 和 SQLite。工作台基于 [mini-SWE-agent 3.1.0](https://github.com/SWE-agent/mini-swe-agent/tree/eea7bc9f9c5eed05a176203c4eb8734c95d26e1e) 的默认 Agent 循环与三种上下文策略开发，保留了[上游来源说明](./backend/vendor/ORIGIN.md)和 [MIT 许可](./backend/vendor/LICENSE.md)。

| 模块 | 职责 |
| --- | --- |
| [对话工作台](./frontend/src/App.vue) · [文件引用](./frontend/src/AskBox.vue) · [项目文件](./frontend/src/ProjectView.vue) · [文件预览](./frontend/src/SourceCode.vue) | 切换项目、预览、提问与追问 |
| [补丁提案](./backend/codepilot/patches.py) · [文件写回](./backend/codepilot/patch_io.py) · [审查面板](./frontend/src/PatchReview.vue) · [代码对比](./frontend/src/MonacoSurface.vue) | 校验已读范围，在副本生成提案，逐文件比较、整批检查冲突、应用和撤销 |
| [模型目录](./backend/codepilot/catalog.py) · [协议转换](./backend/codepilot/protocols.py) · [模型选择](./frontend/src/ModelPicker.vue) | 绑定服务商和型号，处理不同厂商的工具调用格式 |
| [流式响应](./backend/codepilot/streaming.py) · [回答排版](./frontend/src/markdown.ts) | 解析两种 SSE 协议，按工具编号拼接参数，增量渲染 Markdown |
| [对话同步](./frontend/src/useWorkbench.ts) · [运行记录](./backend/codepilot/store.py) | 通过 WebSocket 推送正文，恢复断线进度，处理对话删除与批量撤销 |
| [Agent](./backend/codepilot/agent.py) · [模型适配](./backend/codepilot/providers.py) | 限制访问范围、处理用户反馈和异常回复 |
| [工作区](./backend/codepilot/workspaces.py) · [GitHub 导入](./backend/codepilot/github.py) | 过滤文件、限定目录和文件、执行只读查询 |
| [上下文管理](./backend/codepilot/context.py) · [用量面板](./frontend/src/ContextDialog.vue) | 智能压缩、历史截断、全量保留和统计 |
