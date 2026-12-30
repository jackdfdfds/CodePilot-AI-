# V5.0 真实开源缺陷修复对照

2026-12-30 · 3 个 Python 仓库 · 10 个历史缺陷 · 每题每个系统各尝试 1 次 · 共 141 次真实 DeepSeek Flash 请求

**在每题最多 8 次模型请求的条件下，CodePilot 修好 8 题，原版 mini-SWE-agent 在截止时留下了 3 份能通过测试的改动。** 原版没有在限额内执行最终提交命令。若要求按各自流程交付并通过验收，结果为 CodePilot 8/10、原版 0/10。两个口径都保留，避免把提交超时等同于代码完全无效。

[逐题用量、补丁和测试结果](v5-oss.json) · [题面与仓库版本](../backend/bench/oss_cases.json) · [如何复核](#如何复核) · [开源声明](v5-oss-notices.txt)

## 结果与代价

| 指标 | 原版 mini-SWE-agent | CodePilot |
| --- | ---: | ---: |
| 正式提交 / 提案 | 0/10 | 10/10 |
| 提交并通过验收，预先约定的主指标 | 0/10 | 8/10 |
| 截止时有包内改动 | 4/10 | 10/10 |
| 把未提交的改动也验收，补充指标 | **3/10** | **8/10** |
| 模型请求总数 · 每题平均 | 80 · 8.0 | 61 · 6.1 |
| 模型返回的工具调用项 | 80 | 88 |
| 输入 token，含缓存命中 | 593,471 | 323,237 |
| 命中 / 未命中 | 453,120 / 140,351 | 218,112 / 105,125 |
| 输出 token | 15,017 | 12,330 |
| 按量费用（元） | **0.41896280** | **0.31761448** |
| 每题费用中位数（元） | 0.03908720 | 0.02318960 |
| 总费用 ÷ 可通过的改动数（元） | 0.13965427 | 0.03970181 |

按补充指标，3 题双方都修好，5 题只有 CodePilot 修好，2 题都没修好。原版 10 次运行都以 `LimitsExceeded` 结束，6 次没有留下包内改动。正式成功数为零时无法计算原版每次正式成功的费用。上表最后一行包含所有失败尝试的费用。

**调用与费用。** CodePilot 少 19 次模型请求（23.75%），少花 0.10134832 元（24.19%）。一次模型响应可以包含多项工具调用。CodePilot 共返回 42 项读文件、27 项检索、8 项列目录和 11 项提案调用，原版返回 80 项 Bash 调用。这里按实际模型响应计费，工具项统计包含可能被拒绝的项。比较费用时按模型请求计数，工具返回项另计。

**费用对个别样本敏感。** H2 一题节省 0.07993432 元，占净节省的 78.87%。去掉 H2 后，原版 0.32601464 元，CodePilot 0.30460064 元，差距缩至 6.57%。M2、S2 两题 CodePilot 花费更高。三道双方都有正确改动的题合计 24 对 15 次请求、0.15260976 对 0.04723336 元。

## 仓库与缺陷

| 仓库 | 截止时通过 · 原版 / CodePilot | 模型请求 · 原版 / CodePilot | 费用（元）· 原版 / CodePilot |
| --- | ---: | ---: | ---: |
| [more-itertools](https://github.com/more-itertools/more-itertools) | 2/4 · 4/4 | 32 · 27 | 0.13524800 · 0.11580152 |
| [humanize](https://github.com/python-humanize/humanize) | 1/3 · 2/3 | 24 · 15 | 0.16407672 · 0.07439728 |
| [python-semver](https://github.com/python-semver/python-semver) | 0/3 · 2/3 | 24 · 19 | 0.11963808 · 0.12741568 |

下表中「复现」是上游修复版本的测试在旧源码和官方修复源码上的失败数。「套件」为该题收集的测试项数，包含标出的跳过项。费用四舍五入到小数点后五位，合计按逐次原始用量计算。「无改动」指截止时没有可测的包内源码差异。

| 缺陷 | 修复前 → 官方修复 | 复现 | 套件 | 原版截止状态 | 请求 / 元 | CodePilot 提案 | 请求 / 元 |
| --- | --- | ---: | ---: | --- | ---: | --- | ---: |
| M1 · 超长区间比较与哈希 | [08dca28](https://github.com/more-itertools/more-itertools/tree/08dca284ba5446a026afdc34067b658f9da989eb) → [c629214](https://github.com/more-itertools/more-itertools/commit/c629214760c78c0a2235e896d335cccfb3a64466) | 2 → 0 | 771 | 无改动 | 8 / 0.05435 | 通过 | 8 / 0.04444 |
| M2 · 空输入窗口泄漏占位值 | [4aeb433](https://github.com/more-itertools/more-itertools/tree/4aeb4338ae1407d8da9723e86da99efeb446f719) → [af341af](https://github.com/more-itertools/more-itertools/commit/af341af7fd98bd77246930eed7260ee64f83201e) | 2 → 0 | 767 | 无改动 | 8 / 0.02124 | 通过 | 8 / 0.03714 |
| M3 · 反向切片过度消费 | [b21ec4e](https://github.com/more-itertools/more-itertools/tree/b21ec4ee8e139ebe297e2221980a694bebb69523) → [e6ce1b0](https://github.com/more-itertools/more-itertools/commit/e6ce1b0f65a57c459fc5004ad84158447b65b0ac) | 1 → 0 | 769 | 通过，未提交 | 8 / 0.03619 | 通过 | 7 / 0.02176 |
| M4 · 假值校验器被忽略 | [1ea82a7](https://github.com/more-itertools/more-itertools/tree/1ea82a711c69f590054987b5cb194157f8ce8ac4) → [67fcf64](https://github.com/more-itertools/more-itertools/commit/67fcf640477c78605580f5ee703a54c73c1e7a8a) | 1 → 0 | 768 | 通过，未提交 | 8 / 0.02347 | 通过 | 4 / 0.01246 |
| H1 · 跨时区的相对日期 | [b172d67](https://github.com/python-humanize/humanize/tree/b172d67eac6a623db14020653cb311d29338d01f) → [a47a89e](https://github.com/python-humanize/humanize/commit/a47a89ea9111a5eaba138c391e8a564134a15c60) | 1 → 0 | 745 | 无改动 | 8 / 0.02509 | 漏修 | 4 / 0.02171 |
| H2 · 文件大小跨单位进位 | [7574e0c](https://github.com/python-humanize/humanize/tree/7574e0cc377d80db0d2756fc2c5e0b8799a6f8b4) → [823ad60](https://github.com/python-humanize/humanize/commit/823ad6096e1e5ba82ea876ce761fc2efebd76157) | 6 → 0 | 768 | 通过，未提交 | 8 / 0.09295 | 通过 | 4 / 0.01301 |
| H3 · 远期时间差溢出 | [d16e635](https://github.com/python-humanize/humanize/tree/d16e6352c9785c5ab86de0133222bd22e89b0db2) → [318888d](https://github.com/python-humanize/humanize/commit/318888db38ac12e5aaf3144546a11b8ebe60555d) | 3 → 0 | 866（跳过 2） | 无改动 | 8 / 0.04603 | 通过 | 7 / 0.03967 |
| S1 · 版本切片静默丢失字段 | [72aba3e](https://github.com/python-semver/python-semver/tree/72aba3e5f24239a1e7e6494d4a0845c59e33559e) → [011d37a](https://github.com/python-semver/python-semver/commit/011d37aced80bd24b6744717132b0126aa537967) | 7 → 0 | 679（跳过 1） | 无改动 | 8 / 0.03531 | 通过 | 5 / 0.02180 |
| S2 · 预发布标识族识别错误 | [1d51591](https://github.com/python-semver/python-semver/tree/1d515915d50b31f23fd1fb0f572ef608453e80e3) → [37ae009](https://github.com/python-semver/python-semver/commit/37ae009c7cacab8f1a87157ca2b484b8e18a0a78) | 9 → 0 | 468（跳过 1） | 无改动 | 8 / 0.04235 | 通过 | 8 / 0.08104 |
| S3 · 纯字母构建号无法递增 | [1e87579](https://github.com/python-semver/python-semver/tree/1e8757912f633684e1a65d9d7c7e2270c3c79928) → [ea2524a](https://github.com/python-semver/python-semver/commit/ea2524a51767cefab58a9b3bb6bcf38e5cdc7d54) | 5 → 0 | 372（跳过 1） | 回归，未提交 | 8 / 0.04198 | 旧测试回归 | 6 / 0.02458 |

## 失败复盘

**H1 跨时区日期。** CodePilot 增加了按输入时区计算当天日期的函数，却在 `naturaldate` 里把时间转成普通日期后传给 `naturalday`。后者丢失时区，用户当地的今天仍被显示为明天。CodePilot 的 745 项中有 1 项失败，原版没有留下改动。[上游修复与用例](https://github.com/python-humanize/humanize/commit/a47a89ea9111a5eaba138c391e8a564134a15c60)

**S3 构建号递增。** 双方生成了相同的一段修改，在共用的 `_increment_string` 中为无数字字符串追加 `.0`。新增用例通过，旧用例要求输入 `rc` 仍返回 `rc`，两份补丁都返回 `rc.0`。官方把新逻辑留在 `bump_build` 中。只运行新增测试会把这两份补丁都判为成功。[上游修复与回归测试](https://github.com/python-semver/python-semver/commit/ea2524a51767cefab58a9b3bb6bcf38e5cdc7d54)

**S1 旧断言与新版约定冲突。** 上游将 `Version.parse("1.2.3")[:10]` 从返回三元组改为抛出 `IndexError`，因为切片选到了未定义字段。计分采用同一份修复提交的测试。额外用未更新的原始测试验证时，官方和 CodePilot 在相同的 1 条旧断言上失败，另外 665 条通过、1 条跳过。S2 的一处旧行只有文件末尾换行差异，官方和 CodePilot 都通过原测试。[上游定义变化](https://github.com/python-semver/python-semver/commit/011d37aced80bd24b6744717132b0126aa537967) · [S2 合并记录](https://github.com/python-semver/python-semver/pull/489)

## 实验约定

1. **先固定版本。** CodePilot `5.0.0-dev.1` 固定在 `16202319de054ca34bb11edee155c282d13d6a3a`，本地标签 `v5.0.0-preview.unified-20261230`。原版使用独立的 [mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent) 3.1.0 源码 `eea7bc9f9c5eed05a176203c4eb8734c95d26e1e`。付费前锁定题面、输入摘要、顺序、测试结果、计量和评分代码，SHA-256 为 `6d040c4e5f6bfd6a39afa5a2cd39c94ebc7a47428502728857645ae537e9bf73`。
2. **按历史还原。** 每题取修复提交的第一父提交。两边得到同一份完整文件快照，不提供 Git 历史、官方修改或新增测试。题面根据缺陷行为整理为中文，列出预期，不提供解法。每题单独建会话，固定顺序，两个系统各有 5 次先运行。未因失败换题、重试或增加请求。
3. **隔离验收。** 逐题证明原测试在旧源码通过，换入上游回归测试后出现失败，仅套用官方源码修改后恢复通过。模型结束后，在新容器中将其包内源码改动覆盖到干净快照，运行与官方修复相同的测试。要求测试集合、跳过项和官方通过记录一致，不接受删测或越界修改。提交指标还要求原版返回 `Submitted`，CodePilot 返回 `Proposed`。看到首份未提交改动后，加算了不要求提交的补充指标，保留原计分和全部请求。
4. **真实执行。** 原版从独立解释器加载 [官方模板](https://github.com/SWE-agent/mini-swe-agent/blob/eea7bc9f9c5eed05a176203c4eb8734c95d26e1e/src/minisweagent/config/mini.yaml)、`InteractiveAgent`、`LitellmModel`、`DockerEnvironment`，启用无人值守执行，完成须单独发提交命令。它能用 Bash 看文件、修改和自测。CodePilot 通过 `POST /api/workspaces`、`POST /api/runs` 的 `auto` 入口，把默认的 4 次请求改为本轮的 `max_calls=8`，允许读项目，进度提示选择继续，使用词法检索和结构化提案，无执行命令权限。两边均未对用户仓库应用补丁。独立 pytest 验收由评测器执行，工作台内置的 unittest 验证范围没有改变。
5. **模型与账单。** 两组均调用 DeepSeek 官方 `deepseek-flash`，关闭思考，温度 0，每次最多 3,072 输出 token，每题最多 8 次请求，包含最终提交。原版的 OpenAI 兼容请求通过临时本机计量端点转发，CodePilot 沿用流式请求。密钥留在计量进程。两边费用保护各 1 元。全部 141 个响应均为北京时间 2026-12-30 14:03:10 至 14:09:57 的高峰费率。按[当天官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)计算，缓存命中、未命中、输出每百万 token 分别为 0.04、2、8 元。按量合计 **0.73657728 元**，账户余额差 **0.73 元**，相差 0.00657728 元。按组拆分使用响应中的真实 token 计数，余额差仅用于总额核对。费用只计大模型 API。
6. **运行环境。** Python 3.12.16 容器按镜像摘要固定，无网络、无宿主机挂载、非特权用户、只读根目录，每个容器 1 CPU、512 MiB、进程上限 192。测试执行 pytest 9.0.2 的 `tests/`，关闭第三方插件自动加载，不跑性能基准、文档测试和覆盖率任务。10 份套件合计收集 6,973 项，含 5 个上游条件跳过，跨题有重复。14 份非空改动先独立验收，再重建复验，最后从归档执行一次完整重放。三次运行的测试集合、跳过项和成败结果一致。无改动的 6 次记失败。
7. **兼容处理。** 在两边对称补齐 humanize 构建时生成的版本文件。仅在容器里编译翻译目录时，跳过 Babel 无法解析的日期元数据并规范阿拉伯语目录标识。semver 的测试样例链接仅按指定的 Git 对象展开，不跟随宿主机符号链接。上游测试逻辑不作本地改写。

## 能得出的结论

这批任务中，CodePilot 在很短的请求预算下更常交付能通过回归的改动。8 次限额明显制约了原版的探索、自测和最终提交。10 个缺陷均来自 Python 库，官方源码修复都落在单个文件，选题偏向容易稳定复现的边界条件。每题只运行一次，公开历史也可能已被模型见过。这些结果不代表多文件工程、宽松预算或其他语言上的总体胜率，也不能归因于某一种检索或纠偏策略。

下一轮优先保留这份基线，预先设定更宽的相同预算，单列提交和测试通过，观察差距是否收窄。产品侧可以用 H1 和 S3 设计跨函数回归用例，验证调用方是否丢失输入信息、共用函数是否改变既有语义。另留未见过的缺陷作复核，避免围绕本表调题。

## 如何复核

在包含本次评测脚本的 CodePilot 工作区根目录操作，按[启动指南](quickstart.md)准备 Python 环境。冻结标签只包含被测的应用版本，评测代码在后续提交中。仅审核已有报告时无需模型密钥、网络、Docker 或另外三个仓库。

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -B backend/bench/oss_results.py audit docs/v5-oss.json
& $py -B backend/bench/oss_compare.py
```

第一条检查协议、配对、任务与补丁摘要、测试结果、逐次计量和汇总。第二条列出每题的正式成功、可用改动、请求数和费用，以及两种口径的胜负分布。归档只含来源、结构化用量、行号替换补丁和验证结果等必要信息。可通过 [pytest 用例](../backend/tests/test_oss_reports.py) 核对固定摘要和防篡改检查。

### 从公开仓库重放

准备新的目录。首次获取 Git 历史、锁定的 PyPI 依赖和镜像需要网络。已有这些对象时可以直接重放。执行测试的容器始终断网，不调用模型。

```powershell
$work = Join-Path $PWD (".state/oss-" + [guid]::NewGuid().ToString("N"))
& $py -B backend/bench/oss_suite.py fetch $work
$spec = Get-Content -LiteralPath backend/bench/oss_cases.json -Raw -Encoding utf8 | ConvertFrom-Json
docker pull $spec.image
& $py -B backend/bench/oss_suite.py controls $work --jobs 2
& $py -B backend/bench/oss_results.py replay docs/v5-oss.json --work $work --jobs 2
```

`controls` 对每份快照分别运行旧测试、修复版本测试、官方修复加修复版本测试。`replay` 从 Git 对象重建源码，检查用例快照、官方源码、测试文件和候选源码摘要，再对非空改动运行独立测试。两次运行都应保持相同的用例集合和跳过项。运行失败时先查看该目录下对应题号的日志。

### 重新调用模型

这部分会生成新数据。需要在独立目录准备原版 mini-SWE-agent，保持源码与指定提交一致，并在其目录的 `.venv` 中以可编辑模式安装，不能让它加载 CodePilot 内置副本。实测两个宿主解释器均为 Python 3.10.0。上游环境用 LiteLLM 1.115.0、OpenAI 3.76.1、httpx 0.29.0、PyYAML 6.0.5、prompt-toolkit 3.0.53。CodePilot 使用 httpx 0.28.1。先在完成 `controls` 的新目录中演练并生成自己的协议摘要。检查模型价格和日历，中国法定节假日需给 `lock` 传入 `--holiday`。每批应在同一自然日内完成。

```powershell
$mini = Join-Path (Split-Path $PWD -Parent) "mini-swe-agent"
git -C $mini rev-parse HEAD
& $py -B backend/bench/oss_live.py smoke $work --checkout $mini
& $py -B backend/bench/oss_live.py lock $work --checkout $mini --budget-each 1
```

仅在需要重新付费时，使用本机已有的 `DEEPSEEK_API_KEY` 并显式确认刚生成的摘要。真实调用与演练分开，脚本拒绝在已有扣费凭据的工作目录重复启动。

```powershell
$hash = Read-Host "输入本次 lock 输出的 SHA-256 以确认付费"
& $py -B backend/bench/oss_live.py live $work --checkout $mini --confirm-sha256 $hash
& $py -B backend/bench/oss_results.py score "$work/trials.json" --work $work --jobs 2
& $py -B backend/bench/oss_live.py reconcile $work
& $py -B backend/bench/oss_compare.py "$work/report.json"
```

`reconcile` 只读余额，结算延迟时可稍后单独复查。新运行会受模型升级、缓存和工具选择影响，不应覆盖本次记录。工作目录包含临时快照、原始候选和本地余额信息，请勿提交或公开。

[上游运行适配](../backend/bench/oss_mini.py) · [真实双组入口](../backend/bench/oss_live.py) · [环境与对照验证](../backend/bench/oss_suite.py) · [评分与重放](../backend/bench/oss_results.py) · [两种口径](../backend/bench/oss_compare.py)
