# 智能检索找到代码后，为什么还要读取原文？

**搜索提供位置，读取才提供可核实的证据。** 即使命中了文件，也不能据此认定助手已经看过内容、可以精确引用行号或有权替换该文件。

## 同一条检索路径，两个入口

- **文件面板**　[ProjectView.vue](../../frontend/src/ProjectView.vue) 的 `search` 调用 `POST /api/workspaces/{workspace_id}/search`。默认搜索整个项目内的可用文件。当前 V4 工作区要点文件树下方的“已选”切换范围，才会发送 `selected_files`。仅在提问框勾选文件，面板仍可搜到范围外的结果。[workspace_api.py](../../backend/codepilot/workspace_api.py) 的 `workspace_routes` 按搜索请求创建文件视图，搜索在本机完成。
- **Agent 工具**　`search_code` 省略模式时走精确查找，设置 `mode="smart"` 才使用智能检索。工具还要经过[本轮读取授权](agent.md)。[workspaces.py](../../backend/codepilot/workspaces.py) 的 `LocalProject.search` 负责两种入口的检索分派，`LocalProject.observe` 生成给模型的定位信息。

## 排名如何产生？

1. [retrieval.py](../../backend/codepilot/retrieval.py) 的 `_scan` 只处理可见文件，受文件数和字节数限制。`_sync` 比较内容版本，仅对变化文件重新建块。局部扫描不能据此清除其他目录的缓存。
2. [chunks.py](../../backend/codepilot/chunks.py) 的 `split` 和 `_regions` 负责分块。Python 支持结构化切分，其他文本或解析失败的部分按行处理。返回的行段用于定位。
3. `_bm25` 通过 SQLite FTS5 在允许范围内查词。[vectors.py](../../backend/codepilot/vectors.py) 的 `Vectors.rank` 复用已有向量，在 Qdrant 查询时限定允许的候选 ID。索引中的历史记录不能扩大这次查询范围。
4. `SearchIndex._rank` 调用 `_rrf` 按名次合并，混合模式按问题尝试补充测试或调用关系。去重并核对当前版本后，最多返回 5 个片段。预览旧结果时文件若已改变，应重搜。

## 排障顺序

| 症状 | 优先检查 | 判断依据 |
| --- | --- | --- |
| 智能检索只用了关键词 | 看 `engine=bm25` 与警告 | 混合模式下向量检索失败或超过向量预算，`SearchIndex._rank` 会降级。参考[本机 BGE 设置](../quickstart.md#本地智能检索)。 |
| 智能检索变成精确搜索 | 看 `engine=exact` 与警告 | 索引未挂载时检查 `LocalProject.search`，索引打开或同步异常时检查 `SearchIndex.search`。 |
| 结果过少或旧预览被拒 | 看选中目录、排除项、`limited` 和文件版本 | 范围和[扫描上限](../context-workspaces.md#文件和检索上限)影响结果。若 `preview` 因版本不符返回 409，在相同范围重搜后再打开。 |
| 能定位却没有精确行号 | 核对本轮完成的 `read_file` 实际返回了哪些行 | [citations.py](../../backend/codepilot/citations.py) 的 `sources` 排除被拒绝的读取和截断的超长行。`Source.resolve` 要求整个引用区间落在同一次返回的片段内。跨页拼接、读到互相冲突的正文或直接沿用旧行号都不能作为证据。 |

[store.py](../../backend/codepilot/store.py) 的 `Store._check_answer` 调用 `check_citations`，将无法核实的引用计入 `unverified_citations`。例如，分两次读到第 20–21 行和第 23–24 行时，可以分别引用这两段，直接引用第 20–24 行会丢失行号。需要整段引用时，在本轮获准的范围内一次读全该区间。

## 如何复核

- [检索测试](../../backend/tests/test_retrieval.py) 的 `test_selected_scope_before_ranking_denials_and_same_names` 检查排序前的范围过滤，`test_transaction_failure_and_vector_fallback` 验证两种降级，`test_no_model_local_api_fallback_and_stale_preview` 验证旧预览被拒。
- 同一文件中的 `test_semantic_results_are_not_reads_or_patch_permissions` 验证搜索不能授权写入，`test_flow_from_search_to_reads_and_citations` 走完检索、两次读取和回答引用。
- [引用测试](../../backend/tests/test_citations.py) 的 `test_unread_gaps_and_conflicting_or_ambiguous_reads_do_not_create_evidence` 覆盖行号缺口和内容冲突。

[V4 验收报告](../v4-acceptance.md) 记录了固定题集中混合检索前五名找全 9/10 题，漏项涉及补丁写回。追查写回请直接看[补丁审查与写回](patches.md)。该数字只描述报告中的题集。报告使用模拟厂商回复，真实模型能否稳定地先检索、再读原文并给出准确引用，仍缺少独立实测。

[返回索引](index.md) · [启动与版本核对](startup.md) · [复测步骤](verification.md)
