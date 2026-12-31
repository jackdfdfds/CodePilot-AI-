# 修改提案什么时候写入项目，怎样处理冲突？

**看到任务“已完成”只说明这一轮已结束。** 在完整任务中分别看 `run.exit_status`、`run.verification` 和 `run.patch.status`，区分提案、验证和用户决定。即使开启自动读取，测试通过也需要用户选择应用才写回。

修改多个文件时，模型要求读取的文件可能多于实际获准的文件。在执行记录中核对每轮动作及结果。[超过本轮上限的查询](agent.md#多文件查询为什么只处理前三项)没有原文证据。补查同样需要授权，原有文件仍须通过 `EditProject.originals` 与 `seen` 校验。

## 从提案到写回

1. [agent.py](../../backend/codepilot/agent.py) 的 `Runner._start` 为本机的 `auto` 和显式 `edit` 任务构造 `EditProject`。`auto` 也可以只返回文字，审查入口仅在有实际提案时出现。公开 GitHub 快照只读。已有文件的修改必须有本次获准读取的原文，[检索命中](retrieval.md) 不满足这一条件。
2. [patches.py](../../backend/codepilot/patches.py) 的 `EditProject.plan` 解析 `propose_patch`，由 `EditProject._stage` 按路径分组并在临时副本中构造差异。`replace_seen` 约束替换段。原项目尚未改动。
3. `WorkbenchAgent.execute_actions` 在生成提案后保存 `patch.proposed`。[PatchReview.vue](../../frontend/src/PatchReview.vue) 的 `compare` 读取 `GET /api/runs/{run_id}/patch`，`decide` 通过同一路径的 POST 提交动作和版本号。
4. [store.py](../../backend/codepilot/store.py) 的 `Store.decide_patch` 检查状态、版本号和活动任务，处理重复提交。应用和撤销都经由 [patch_io.py](../../backend/codepilot/patch_io.py) 的 `write_patch`，将变更记录保存在同一上下文中。

| 动作 | 合法转换 | 写磁盘前需要确认 |
| --- | --- | --- |
| `apply` | `pending → applied` | 当前文件仍符合生成提案时的原始状态 |
| `discard` | `pending → discarded` | 只保存处理状态，不写项目文件 |
| `revert` | `applied → reverted` | 当前文件仍符合应用后的状态，避免覆盖后续编辑 |

## 公开参数变化

[patches.describe](../../backend/codepilot/patches.py) 生成新提案时，在本机比较修改前后已有 `.py` 文件的源码。[signature_changed](../../backend/codepilot/signatures.py) 只检查两版都有、名称唯一的公开模块函数及公开类直接定义的公开方法。参数名称、顺序、位置或关键字限制、可变参数、默认值表达式的变化都可能触发提示。即使只多一个可选参数，也值得检查调用方。

提醒放入已有的 `FileChange.risks`，在[审查面板](../../frontend/src/PatchReview.vue)汇总显示。不会把签名或默认值发给模型，也不会改变测试结论、应用和撤销条件。历史提案沿用生成时保存的风险列表。纯类型注解和排版不触发。新增、删除、私有或重名定义、解析失败和运行时装饰器的影响不在此项检查内。参见[行为测试](../../backend/tests/test_signatures.py)。

## 发送时右栏如何保留？

[App.vue](../../frontend/src/App.vue) 用任务 ID 区分提案。[连续发送](agent.md#连续发送)时直接保留原来的提案。必须重新加载时，`reviewRun` 暂留同一工作区、同一 ID 的差异，加载完再核对归属。提交、加载或任务运行期间锁住写操作。后到的回执必须与当前任务 ID 相符，仅标题或问题相同不足以触发自动打开。

桌面端的空栏或自动打开的审查可跟随新提案。手动查看的差异、源码和窄屏主动打开的文件不被替换。[ProjectView.vue](../../frontend/src/ProjectView.vue) 仅在提交期间锁住勾选，选区内容相同时保留搜索结果。用户切换项目、主动切换对话或新建对话时关闭旧面板。相关用例见[浏览器回归](../../frontend/e2e/workbench.spec.ts)。

## 长回复的滚动范围

长问题或多轮历史可以把回答标题推到可视区下方。[标题组件](../../frontend/src/CodePilotBrand.vue) 的屏幕阅读器标签采用绝对定位。[样式](../../frontend/src/style.css) 在 `.pilot-brand` 上建立定位范围，使标签随标题在对话内滚动。它若相对外层 `.desk-body` 定位，即使视觉上被裁剪也会撑高文档。

[App.vue](../../frontend/src/App.vue) 只修改中间 `main` 的 `scrollTop`。长回复按容器内的相对位置和顶部留白定位。若已展开操作记录，优先定位正文。用户已经上翻时，完整回答到达后仍保留阅读位置。避免在此调用会滚动多层祖先的 `scrollIntoView()`。

## 替换失败后如何定位？

展开任务的请求记录，先看失败动作的目标和原因。[EditProject._stage](../../backend/codepilot/patches.py) 先确认整批路径范围，再按文件处理替换。提示中的“第几处”按该文件在提案里的替换顺序计数，从 1 开始。模型下一次提交仍须包含整批修改，前一次的成功片段不会留在工作副本中。

| 现象 | 如何修正 |
| --- | --- |
| 原文未匹配 | 去掉行号，按已读原文核对缩进和空行。提示给出的相邻行只用于定位，匹配规则没有放宽。 |
| 原文不唯一 | 补上已经读取的相邻代码。若只读过文件的一部分，错误提示不会区分未读区域里是否有匹配。 |
| 新旧内容相同或替换重叠 | 删除没有变化的项，把重叠处合成相对于同一原件的一段替换。 |
| 同一原因连续三轮出现 | 在暂停卡片核对目标和原因。选择“继续修正提案”后仍然使用原来的请求上限。最后一次失败时核对任务提示和服务商返回的用量。 |

失败记录不保存模型提交的错误原文或替换正文。当前提案仍需[用户审查](../quickstart.md#审查修改)，只有明确应用才写回。可对照[补丁错误回归](../../backend/tests/test_edit_completion.py)和[浏览器刷新用例](../../frontend/e2e/workbench.spec.ts)。

## 补丁验证

1. 本地待审查补丁在 [PatchVerification.vue](../../frontend/src/PatchVerification.vue) 展开验证说明。只有点击“开始验证”或“重新验证”才提交 `POST /api/runs/{run_id}/patch/verify`，请求包含当前 `revision` 和 `consent: true`，不接受命令、路径或镜像参数。旧后端没有 `can_verify` 时沿用“未运行测试”。
2. [Store.verify_patch](../../backend/codepilot/store.py) 校验提案、冲突和并发状态，返回 202。后台线程在数据库锁外运行 Docker，用现有事件流同步两个阶段的进度。验证占用单任务名额，期间不能重复验证、应用、丢弃或删除该对话。服务重启时，未完成验证转为未验证，保留待审查补丁。
3. [verification.snapshot](../../backend/codepilot/verification.py) 按任务选择、拒绝记录和项目过滤规则创建副本，固定测试，计算快照指纹。模型不能提交对任意层级 `acceptance/` 的改动。程序不会自动运行补丁新增的测试。
4. [容器适配器](../../backend/vendor/minisweagent/environments/docker.py) 为两份副本各启动一个容器，以同一镜像 ID 运行 [unittest 入口](../../backend/codepilot/isolated_unittest.py)。按相对路径、测试类和方法比对。面板区分通过、失败、未复现、未验证，显示前后计数。无验证记录时保持“未运行测试”。
5. 验证结束、重新比较和应用前重新核对文件。原有结果失效时，审查响应的 `verification_stale` 提醒用户。沿用过期结果提交应用会返回 409 并将记录改为未验证。用户可以重新比较和验证，或核对差异后自行决定。应用和撤销均保留最近一次验证记录。

当 `status` 为 `passed`、`fixed` 大于 0 且 `after.acceptance` 为 0，[面板](../../frontend/src/PatchVerification.vue)显示[仅公开测试通过](../v5-public-only.png)。这只是展示验证范围，原来的验证数据、审批和写回条件不变。结果过期与未复现的提示优先。待审时可以在授权范围内补入独立测试并重新验证。

[操作步骤](../quickstart.md#验证补丁) · [运行范围](../context-workspaces.md#验证时哪些文件会运行) · [测试与失败路径](../../backend/tests/test_verification.py) · [离线对照脚本](../../backend/bench/verify_repairs.py)

## 一个文件冲突，为什么整批都停了？

`write_patch` 先对整批文件做 `_check`，随后逐个进入 `_swap`，写后再检查。发现冲突时不要强制重写。先在工作台比较本地内容，核对是文件内容、路径、上级目录、链接还是版本发生变化。目标已改变时保留现有改动，根据最新原文重新生成提案。

若部分文件写入后发生异常，已进入的上下文会尝试回滚。这里不能据此承诺断电或进程强制终止时的跨文件原子性。

## 如何复核

[补丁测试](../../backend/tests/test_patches.py) 中，`test_review_roundtrip_reopen_and_undo` 检查重开与撤销，`test_whole_batch_stops_if_any_file_changed` 检查整批冲突，`test_write_failure_rolls_back_earlier_files_and_keeps_review_open` 检查失败回滚。应用与撤销后的索引更新见[检索测试](../../backend/tests/test_retrieval.py)的 `test_apply_revert_refresh_smart_cache`。

[返回索引](index.md) · [工作台操作](../quickstart.md#审查修改) · [复测步骤](verification.md)
