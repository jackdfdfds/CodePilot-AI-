# 一次问答如何执行，开启自动读取后为什么还会暂停？

**自动读取只处理文件访问授权。** 即使已经获准读取，连续查询没有新进展时仍会暂停。排查当前工作区的任务时，先看 [app.py](../../backend/codepilot/app.py) 的 `GET /api/runs/{run_id}` 返回的状态和最后一轮。

| 任务快照 | 正在等什么 | 对应操作 |
| --- | --- | --- |
| `status=waiting`，最后一轮有 `status=waiting` 的动作 | 用户决定是否允许该操作 | [Run.pending](../../backend/codepilot/schema.py) 找到等待中的动作。按动作 ID 向 `/actions/{action_id}` 提交决定，由 [Store.decide](../../backend/codepilot/store.py) 处理。 |
| `status=waiting`，最后一轮 `progress.kind=pause` 且尚未选择 | 重复查询后的下一步 | 用该轮的 `number` 作为 `round_number`，向 `/progress` 提交 `answer` 或 `continue`。停止任务单独走 `/cancel`。 |
| `status=completed` 且 `patch.status=pending` | 修改提案待审 | 到[补丁审查](patches.md)比较差异。此时无需继续授权读取。 |

表中的操作均为 `POST /api/runs/{run_id}` 下的子路径。前端调用见 [useWorkbench.ts](../../frontend/src/useWorkbench.ts)。

## 从发送到显示

1. [App.vue](../../frontend/src/App.vue) 的 `submit` 组装请求，[useWorkbench.ts](../../frontend/src/useWorkbench.ts) 的 `send` 发送给后端。创建任务走 `POST /api/runs`。[app.py](../../backend/codepilot/app.py) 同时提供任务查询、事件和 `/api/updates` WebSocket。
2. [agent.py](../../backend/codepilot/agent.py) 的 `Runner._start` 核查模型、同意状态、选择范围和工作区类型。`ask` 使用 `LocalProject`，本机 `auto` 和 `edit` 使用 `EditProject`。创建新任务后才启动执行线程。`Runner._drive` 组合模型、审批环境和 Agent。
3. [providers.py](../../backend/codepilot/providers.py) 的 `ProviderModel._request` 按剩余次数选择工具，调用服务商。模型提出的查询经过 `ReviewEnvironment.execute` 处理授权，实际观察由 [workspaces.py](../../backend/codepilot/workspaces.py) 的 `LocalProject.observe` 完成。
4. `WorkbenchAgent.execute_actions` 记录该轮动作和用量。普通回答、生成提案和未完成的回答会走不同状态。[store.py](../../backend/codepilot/store.py) 保存任务和事件。浏览器通过 `useWorkbench.ts` 的 `connect` 获取更新。

## 连续发送

[useWorkbench.ts](../../frontend/src/useWorkbench.ts) 的 `send` 用 `append` 接入创建成功的任务。按服务端的 `parent_id` 截取同项目中最近 20 轮已显示的上文，保留输入框、已展开的操作记录和右栏。停止后跳过已取消的那轮，独立提问清空上文。打开历史、切换对话或发现本地记录缺失或过期时，`choose` 从服务端恢复会话。

提交期间的实时更新可能比创建回执先到。按任务 ID 对照更新和回执，保留版本号较高的记录。此时 [App.vue](../../frontend/src/App.vue) 暂不显示“返回当前对话”。如果用户已经切换页面，迟到的回执只更新记录。提交结束即释放暂存的更新。[AskBox.vue](../../frontend/src/AskBox.vue) 立即防止重复提交，等待超过 180 毫秒才显示转圈图标。

## 读取授权和追问

[App.vue](../../frontend/src/App.vue) 在本地项目且 `/api/bootstrap` 返回 `unified_tasks: true` 时发送 `intent=auto`，包括修改草稿、追问和从历史继续时。每轮使用 [AUTO_SYSTEM](../../backend/codepilot/providers.py)，由原来的模型在正常请求中选择文字回答或调用 `propose_patch`。当前请求决定任务，历史只用于理解指代。消费上限不变，任务提示和工具定义仍计入输入。实际是否生成提案看 `run.patch`。

公开 GitHub 快照和不支持统一入口的旧服务走 `ask`。快照即使收到 `auto` 也会在服务端转为 `ask`，显式 `edit` 仍返回 422。未传 `intent` 的 API 客户端继续只读。旧对话和显式修改实验保留原来的 `ask`、`edit` 记录和提示。

追问不沿用上一轮的单次读取许可。项目与服务商的自动读取偏好另由 `accessKey` 管理，所有写回都要由用户确认。

| 现象 | 核查位置与依据 |
| --- | --- |
| 允许了后续读取，仍然读不到某文件 | `ReviewEnvironment.execute` 检查本次选择和授权。已拒绝的读取会排除该文件，后续授权不能扩大原有范围。 |
| 切换服务商后不能直接带历史追问 | `Runner.build_prompt` 核对同一工作区、父任务状态和分享选择。允许带入时取上一轮问题及回答末尾最多 8,000 个字符，先清理旧行号，不把旧工具输出当成本轮证据。 |
| 压缩后仍触发请求上限 | [默认值](../../backend/codepilot/__init__.py) 为每次任务 4 次请求，上限 12。摘要也消耗请求。看 [context.py](../../backend/codepilot/context.py) 的 `ObservedContext` 和 [providers.py](../../backend/codepilot/providers.py) 的 `BaseModelAdapter.reserve_call`。 |
| 最后一次请求没有搜索工具 | `ProviderModel._request` 只允许根据已有资料回答或在本机项目按要求提交提案。`ask` 和选择“直接回答”时都不能提交提案。 |

## 多文件查询为什么只处理前三项？

在本机项目中，模型偶尔在一次回复里要求读取四个文件。旧版在流式回复的第 4 个工具索引处报格式错误，普通回复则报调用超限。两条路径都发生在文件审批之前。

1. [解码器](../../backend/codepilot/streaming.py)和 [ProviderModel](../../backend/codepilot/providers.py) 允许先校验最多 6 项。若有 4～6 个有效的目录、检索或读取动作，按原顺序只将前三项交给审批环境。未执行项没有读取权限、原文证据或工具结果，也不会自动排队。不得把提案混在查询里。
2. [执行记录](../../frontend/src/TraceView.vue)从 `Round.note` 显示省略数量。下一次主请求收到同一条提示，可以在权限和预算内补查。摘要不接收这条提示，也不会清掉它。需要完整回传工具轮次的 Kimi、只读问答、直接回答、摘要和最后一次请求均不启用超量处理。
3. [上下文选择](../../backend/codepilot/context.py)为修改任务保留倒数第二次请求用于查询。若已有请求，剩余 2～4 次时，[WorkbenchAgent.edit_hint](../../backend/codepilot/agent.py) 按摘要实际消耗后剩余的次数提醒模型。最后一次仍只能提交一份提案或说明限制。用户选择直接回答时禁用所有工具。

若最后一轮仍请求读取，或混入未授权工具、越界路径和无效批次，任务仍可能失败。排查时区分请求额度尚有剩余的失败、耗尽额度的失败和已生成提案但测试失败。见[新旧对照](../v5-recovery.md)。

**末轮仍在查询文件**　此时不会执行读取、写回项目或追加请求。[RejectedTurn](../../backend/codepilot/providers.py) 将安全的原因和本次完整响应中已返回的用量交给 `Runner._drive`。在执行记录中核对本轮的 `warning` 和 `usage`。厂商未提供计数或流在解析完成前中断时，用量可以为空，不能视为免费，也不会套用前一轮的数字。

## 如何核对跨文件接口？

获准读到至少两个不同文件的完整行后，[WorkbenchAgent.edit_hint](../../backend/codepilot/agent.py) 会提醒模型分别按原入参推演公开函数。`auto` 的提交建议只适用于本轮明确要求改动的任务。倒数第二轮仍可查询，最后一次可提交提案或回答。请求上限包括摘要，用户选择直接回答时没有这些提示和工具。

[接口分析](../../backend/codepilot/interfaces.py)只从[本轮选中的上下文](../../backend/codepilot/context.py)取成功的工具结果。文件必须仍在本次已读范围内，片段以第 1 行开始且所有行都已完整获准。它不重新打开文件，不运行源码，也不从摘要、搜索或被压缩掉的片段找调用点。

- Python 文件按语法树识别已有的直接导入、顶层函数签名及调用关系。遇到明确的字典、列表和一致的元组追加形式时，提示模型保留容器类型和字段结构。最多检查 8 个可解析的模块，输出最多 6 条关系。提示只包含标识符和结构，不摘录注释、字符串值或任意表达式。
- 默认开启原调用示例。对于单参数函数收到的元组列表，展示原有字段和顺序。对于字典字面量，提醒核对普通字典 API 和连续更新。对于上游函数的返回值绑定后取第 0 项作为下游入参的调用，提醒分别推演原始输入和单独调用。只描述已识别的结构，示例和关系合计最多 800 个字符。见[单独对照](../v5-completion.md#调用示例版的单独对照)。
- 在已有调用示例内，`preserve_boundaries` 默认开启。若被调用函数在拆字段前只过滤空行，提醒区分空行、全空字段和空白文本。若调用方用 `zip` 对齐两份结果，且两侧用相同的显式分隔符切分，提醒保留首尾处理后的空段和中间空段。只在本机比较分隔符，提示不复制字面量，不新增模型请求。见[回归对照](../v5-preservation.md)与[识别范围测试](../../backend/tests/test_preservation.py)。
- 对同一调用链，若负责跳过空行的函数返回的首项又作为参数传给另一函数，`header_checks` 会提示独立核对两个入口。需求允许表头带 BOM 时，读取入口要在解析引号前处理标记，独立转换入口也要检查标记与空白的清理顺序。无关的解析函数、其他下标或未保留在上下文中的读取不会触发这条提示。
- `state_checks` 检查一类容易误改的字典状态。调用方只在 `d.get(k)` 为真时将同一键置为 `None`，而导入的二参函数直接返回 `not d.get(k)`。后者无法区分缺键和已置空。此时提示模型保留原分支，分别推演未命中后首次登记、置空后重复登记。仅当字典、键、参数次序和两个函数都能从保留的源码中对应时才提示。负条件、带默认值的查询、含 `else` 的重置分支、被遮蔽的调用都不触发。见[库存订单回归](../v5-unified.md)。
- 这项静态检查不能判定动态分派、运行时类型和所有依赖。其他语言、无法解析或证据不足时退回一般性提示。辅助文字会增加输入用量，超出安全输入空间时先省略新增提醒。没有附加模型调用、读取授权或自动运行测试。
- 补丁被拒后提示逐项修正，重复同类失败仍会暂停。用户选择“继续修正提案”只消耗原预算，不能绕过授权或审批。参见[补丁定位与重交](patches.md#替换失败后如何定位)。

## 一个文件里怎样核对时区和辅助函数？

即使只读过一个文件，允许修改的任务也可以得到[同文件检查](../../backend/codepilot/local_checks.py)。它从当前请求保留的工具结果中，倒序取最多 8 个包含函数定义的 Python 片段。每段不超过 160 行、8,000 字符，支持从文件中间开始。逐行核对工具返回的行号与本轮已读范围。被拒、排除、压缩掉或行号不全的片段不能提供证据。不重新打开文件、不执行源码，也不增加请求额度。

- 日期被截成日历值、又使用本机的今天时，提醒保留原时区，检查参照日和下游实参。当前问题明确涉及时区且已读调用涉及时间或时区参数时，还可提示区分改时区标记与换算时间点。
- 同一文件中看到调用方和被调函数时，检查原值返回分支和参数转发。若共用函数在条件不满足时返回原输入，提醒先判断新行为是否只适用于某个调用方。一般的传参提醒只选择当前问题点名的调用方。提示最多列出两对名字，不拼接源码表达式。
- 这些都是静态线索，不能确认运行时的绑定、所有分支或实际测试结果。有具体的跨文件证据时两类提示都可保留。同文件提示优先于泛化的跨文件提醒。统一入口仍要求用户明确提出改动，旧版只读问答和直接回答不追加修改建议。

## 哪些边界会收到检查建议？

本地 `auto` 或 `edit` 在生成提案前可以得到以下提示。`ask`、用户选择“直接回答”及摘要请求不会收到。`auto` 仍按本轮问题决定解答还是修改。提示计入输入用量，空间不足时 [ObservedContext](../../backend/codepilot/context.py) 优先保留证据和请求预算。

| 场景 | 什么条件触发 | 核对什么 |
| --- | --- | --- |
| 反向切片 | 当前问题涉及切片或负步长，已读函数先为省略的终点赋值，再因终点为负把同一底层迭代器全部加入缓存，另一个分支用 `islice` 限量读取 | 区分省略与显式负终点，扣除已有缓存，检查实际读取量和下一项 |
| 空输入 | 问题涉及窗口、补齐或空输入，已读函数用 `chain` 和 `repeat` 追加宽度减一项，再将结果与同一宽度传入双参数调用 | 在补齐前判空，保留真实的 `None`，核对短窗口与谓词调用 |
| 非有限值 | 问题提到非有限数、无穷、`NaN` 或 `Inf` 等，已读分支以 `int` 转换形参并在部分转换异常时返回，未见覆盖溢出的处理 | 首次转换就可能抛错，分别检查无穷和超大有限值，保留后者原有的溢出行为 |
| 分页排序 | 已读模块里有直接导入的排序和比较函数，调用方在同一推导式中筛选排序返回的元素，比较函数对两边相同下标做严格比较 | 筛选与排序共用相同字段和方向，核对同值、恰好等于边界、边界记录已移除 |

前三项由 [local_checks](../../backend/codepilot/local_checks.py) 分析当前问题和保留片段。每种建议最多出现一次。缺少可解析函数头的残缺片段会跳过。[迭代器](../../backend/codepilot/iterator_checks.py)与[数值转换](../../backend/codepilot/numeric_checks.py)只返回固定文案。跨文件排序检查沿用 [interface_notes](../../backend/codepilot/interfaces.py) 的授权条件和 800 字符上限。这些规则只覆盖部分静态写法。[离线验证](verification.md#边界检查与签名复核)单列提示触发和补丁实际行为。

## 首轮搜索为空会自动重试吗？

不会。[WorkbenchAgent._check_progress](../../backend/codepilot/agent.py) 仅在第一轮全部动作都是已执行且无匹配的搜索、没有未执行项时记下一个标志。尚未读到源码、范围内还有可读文件且剩余至少两次请求时，`edit_hint` 可在下一次主请求中提醒模型按用户指定的顺序复查，或换线索定位现有实现。拒绝、报错、混合结果不会触发。模型仍可以直接回答，是否暂停继续按连续重复次数判断。

## 为什么第三轮会停？

[progress.py](../../backend/codepilot/progress.py) 的 `ProgressTracker.check` 按轮比较操作、目标、版本、结果类别和结果指纹。当前集合没有新项且没有真实变更时可能计为重复。同轮重复动作不会累加多轮。连续第二轮提醒，第三轮暂停。新结果、版本变化或写入可打断重复。

[agent.py](../../backend/codepilot/agent.py) 的 `WorkbenchAgent._check_progress` 处理暂停。`Store.decide_progress` 把选择绑定到具体轮次，继续查询不会扩大读取权限。只剩一次请求时都不能再查文件。本机 `auto` 的“继续处理”仍可回答或生成提案，“直接回答”禁用所有工具。

**为什么提交第 3 轮决定会返回 409？** 摘要消耗请求次数，但不参与重复计数。若前两次查询后插入一次摘要，第三次重复查询对应第 4 轮。应取最新暂停轮的编号，不能把 `progress.count` 当作 `round_number`。已处理的旧选择也不能解除下一次暂停。

## 如何比较有无纠偏

工作台默认使用 `WorkbenchAgent`。[多文件实验](../../backend/bench/live_multifile.py)在独立进程中通过 `Runner.agent_type` 切换策略，浏览器没有关闭纠偏的参数。关闭组没有提醒事件，[统计脚本](../../backend/bench/multifile_metrics.py)会给每个任务内相同的工具观察分配相同编号，再按连续轮次识别重复。一次并行调用包含旧结果和新结果时不算空转。第二次相同查询计 1 个重复轮次，连续四次则计 3 个。

通知写入记录后，还要检查下一次模型调用的实验记录。计量器检测到实际请求含有纠偏文字时才会把记录中的 `guidance` 标成真。压力工单会引导模型反复查旧入口，解读时与常规工单分开。[实测结果和复现](../v5-multifile.md)

## 回归入口

- [统一入口](../../backend/tests/test_unified.py)覆盖单轮计费、历史追问、待审补丁、末轮提示、快照只读和请求重试。浏览器复测见[同一输入框先问再改](../../frontend/e2e/workbench.spec.ts)。
- [读取权限](../../backend/tests/test_run_permissions.py) 的 `test_run_grant_cannot_expand_a_selection` 和 `test_denied_file_stays_excluded_after_grant_and_followup_waits`。
- [重复检测](../../backend/tests/test_progress.py) 的 `test_batch_is_one_attempt_and_new_information_takes_precedence` 和 `test_continue_is_not_an_approval_and_cannot_reverse_a_denial`。
- [多文件实验](../../backend/tests/test_multifile.py) 的 `test_matched_task_records_and_blind_holdouts` 检查两组的连续重查、提醒、继续和独立用例隔离。
- [纠偏用例](../../backend/tests/test_progress.py)中的 `test_summary_cannot_hide_warning_or_consume_the_direct_answer` 覆盖摘要改变轮号，`test_old_choice_cannot_release_a_later_pause_or_increase_budget` 覆盖过期决定。
- [多文件中止回归](../../backend/tests/test_edit_recovery.py)覆盖普通与流式超量查询、跳过与拒绝、整批校验、最后一轮和摘要计费。
- [接口和预算回归](../../backend/tests/test_edit_completion.py)覆盖保留的已读原文、别名和遮蔽、容器形状、提案反复被拒、末轮用量和真实对照的输入隔离。
- [同文件回归](../../backend/tests/test_local_checks.py)覆盖中段读取、日历与时区、共用函数原值返回、遮蔽及问答和修改的请求边界。[真实模型对照](../v5-local-checks.md)分别报告旧题、新题和反向复测。
- [统一入口多文件测试](../../backend/tests/test_unified_multifile.py)检查库存提示触发范围、未授权和截断的读取、两组首轮请求及实际末轮指令。[存档测试](../../backend/tests/test_unified_reports.py)检查 30 对工单、费用归属和历史订单回归。
- [上下文策略](../../backend/tests/test_context.py) 的 `test_reserved_last_answer_falls_back_to_whole_turns`。

[返回索引](index.md) · [智能检索与引用](retrieval.md) · [复测步骤](verification.md)
