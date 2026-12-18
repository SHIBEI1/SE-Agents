# 任务一 · 议题讨论与范围收敛

基线为 origin/homework1 的 98c6a7e，开发分支为 optimize/deliberation-v2。指定的 D 盘目录只有源码，没有 Git 元数据。使用桌面已有同源仓库建立独立工作树，保留 fix/human-funnel-rebased 的工作区。仓库未找到 AGENTS.md。阅读了 README、design-v2、assignment1-convergence、漏斗契约与相关回归。

## 现状和取舍

| 原有能力 | 基线定位与不足 | 本次做法 |
| --- | --- | --- |
| 已实现 | workflow.Workshop 的 LangGraph、Blackboard、四角色独立发散、semantic 合并、H1/H2/H3、冻结、评分、签署、恢复及规格校验 | 继续沿用。保留 H1 展示上限 8、选择 1–3，H2 单一可行项可跳过，H3 没有取舍时自动记录。保留附件基线入口原有路由 |
| 部分实现 | deliberation.record_objections 与 decision_policy.duplicate_issue 会丢掉重复报告细节，近似文案可能跨业务合并 | 同方案同版检查类型、等级、类别、假设与新依据。近似匹配再要求共同依据和相同行动。保留重复报告、轮次和各提出者 |
| 部分实现 | phases.respond 按候选统一交原作者，prepare_revisions 要求完整候选，negotiation.apply_revision 可能重开无关议题 | 按候选与责任角色分批，原作者汇总修订。以可写字段合并补丁，拒绝越界补丁，兼容原完整输出并只应用许可字段。复核优先原提出者，排除作者和回应者 |
| 部分实现 | decision_policy.review_dependencies 哈希含版本、全部异议及决策，里程碑已有部分复用 | 共同依赖包含目标、约束、范围、事实、P0 与关键设计。局部依赖按提出者、贡献者、责任人、复核人过滤。用户席不依赖成本字段或资源章节。签署仍核对旧回执摘要并绑定新快照 |
| 部分实现 | funnel.prepare 看到“部署”就过滤，可能丢失内网需求 | 联合判断功能、提问方式、可见影响和选项，保留内网、离线与协作产品需求，必要时改写标题和选项。沿用服务端范围检查及显式变更通道 |
| 缺失 | decision_policy.adjudicate 统一处理 P1，缺少逐项裁决说明 | 校验已记录选择和冻结版本，排除硬阻断，按项保存选择、版本、可用证据、回应或评分理由、风险及验证行动。仍保留反对意见。P2/P3 走原延期，事实异议继续走证据门 |
| 缺失 | Service.create 与 CLI、Web 的默认上限不同，Store.stage_metrics 缺角色和缓存统计 | 共用 FULL_BUDGET，入口显式覆盖优先。保留 SQLite 写事务预留，重试逐次计费。漏斗将全局额度的 25% 留给规格阶段；规格阶段自身仍有单独额度。运行诊断按已保存记录生成 |

## 流程

### 优化前

```mermaid
flowchart TD
 A[想法与需求理解] --> B[发散、语义合并、可行性]
 B --> C[H1 筛选] --> D[交叉审查]
 D --> E[原作者按方案回应] --> F[完整候选修订与复核]
 F -->|继续| E
 F --> G[评分与 H2 唯一选择] --> H[H3 范围冻结]
 H --> I[裁决、提案签署] --> J[生成规格、追溯及验收]
```

### 优化后

```mermaid
flowchart TD
 A[想法与需求理解] --> B[多角色发散、去重、可行性]
 B --> C[H1 保留一至三个方向] --> D[首轮交叉审查]
 D --> E[归并、证据检查、按角色分批]
 E --> F[定向回应与字段补丁] --> G[独立复核与进展检查]
 G -->|仍有可处理议题且未超限| E
 G -->|阻断或预算不足| X[暂停并记录原因]
 G -->|可比较| H[评分、H2 选定唯一方向]
 H --> I[仅真实产品取舍进入 H3、冻结范围]
 I --> J[逐项裁决、预检、复用或重签]
 J -->|硬缺陷未解决且无修复额度| X
 J --> K[生成规格、范围与追溯校验、确认后交接]
 K -->|不一致且修复失败| X
```

为兼容下游，提案签署仍在规格生成前。规格生成后由 Workshop 的 requirements、design 和 orchestrate 路径执行范围、追溯、审批指纹等校验。没有另加四次规格签署调用。仅附件与想法加参考规格继续使用原 Service.create 分支，不强制全部走三轮筛选。

## 数据与边界

- 在 Objection 上复用 id、option_id、reason、author、severity/blocking_level、option_version、status。证据来自 basis_ids、evidence_id 及 transitions，结论来自最后一次流转及 decision_id。新增 category、affected_sections、assigned_to、reviewer、revision_count、created_round、resolved_round 和 reports。沿用 open、proposed、awaiting_review、resolved 等状态，分配由字段表示，实际修改由 REVISE 事件记录。
- 安全、数据、技术问题分配给 tech，交互与偏好给 user，成本和需求完整性给 pm，验收给 devil。多个维度同时命中时按分类顺序选择主责。独立复核的资格限制高于原席优先。
- 默认每议题 2 次修订，漏斗每方案 2 次，停滞 2 轮。沿用 practical_review 默认 1 轮、普通模式上限 3 轮。程序检查回到历史核心方案或完整旧稿的补丁。未修改或无效补丁不会制造新版本。达到上限后交由既有裁决、候选资格和阻塞路由处理。
- CLI describe 增加 run_metrics，也可调用 Service.run_metrics(run_id)。状态来自持久化运行记录，以附加字段表达 COMPLETED、COMPLETED_WITH_DEFERRED_ITEMS、NEEDS_USER_DECISION、BLOCKED、BUDGET_EXHAUSTED，保留原 status 和异常状态。等待输入包括确认停点。统计口径为模型尝试含失败、成功缓存读取、签署复用、当前黑板合并记录、协商轮次及 human 决策数。unmetered 标出缺少完整用量的请求。阶段和角色统计是同一批回执的两种分组，不能相加。
- 完整流程默认 100 次、800000 Token。CLI 和 Web 显式设单次输出 8192，直接 SDK 默认为 4096。保留 legacy、planning、构建入口的独立限制。25% 为讨论侧预留，默认规格阶段上限 160000，预留不自动扩大该上限。

## 参考实现

参考 [SE-group1 规格会议](https://github.com/Peanora/SE-group1/blob/2d1b969/docs/SPECIFICATION_MEETING.md) 的独立提案、同版质疑和原席复核，以及 [问题分流](https://github.com/Peanora/SE-group1/blob/2d1b969/docs/tasks/specification-issue-routing.md) 的局部返工与业务裁决。其 [requirements.mjs](https://github.com/Peanora/SE-group1/blob/2d1b969/lib/agentic/spec/requirements.mjs) 将来源、排除项、决策和开放问题结构化，并校验编号及引用结构。[design-review.mjs](https://github.com/Peanora/SE-group1/blob/2d1b969/lib/agentic/nodes/design-review.mjs) 带回历史阻塞并单独复查测试覆盖。这里采用本项目的 Blackboard、Pydantic、事件和 SQLite 实现。按 [VERIFICATION](https://github.com/Peanora/SE-group1/blob/2d1b969/docs/VERIFICATION.md) 区分比较条件与可证明结论。

## 离线对照

未确认可用的付费授权额度。没有读取 D 盘密钥或请求真实供应商。使用同一脚本、固定 mock、相同输入和答复策略。两版均显式指定 100 次、800000 Token、输出上限 4096 和基线预留比例 0.15，便于隔离默认配置差异。以项目现有字符计数估算，每组都经过 H1、H2、H3 和计划确认并完成。

| 案例 | 调用 前→后 | 输入估算 前→后 | 输出估算 前→后 | 总量估算 前→后 |
| --- | ---: | ---: | ---: | ---: |
| 校园自习空间查询系统 | 36→36 | 50228→47201 | 6214→6211 | 56442→53412 |
| 个人待办事项管理系统 | 36→36 | 50228→47201 | 6214→6211 | 56442→53412 |
| 多用户会议室预约系统 | 36→36 | 50228→47201 | 6214→6211 | 56442→53412 |

每例估算总量减少 3030，约 5.37%。三个输入长度相同且共用固定回复，效果主要反映提示结构变化。未观察到调用次数下降，不能据此推断真实费用、质量或多轮修复效果。

## 文件清单


- `assignment-1/assignment1/argumentation.py`
- `assignment-1/assignment1/decision_policy.py`
- `assignment-1/assignment1/deliberation.py`
- `assignment-1/assignment1/funnel.py`
- `assignment-1/assignment1/negotiation.py`
- `assignment-1/assignment1/phases.py`
- `integration/app.py`
- `integration/budgets.py`
- `integration/cli.py`
- `integration/models.py`
- `integration/prompts.py`
- `integration/schemas.py`
- `integration/service.py`
- `integration/storage.py`
- `integration/workflow.py`
- `scripts/compare_deliberation_mock.py`
- `tests/test_deliberation_v2.py`
- `docs/deliberation-v2.md`

## 验证与复现

在新工作树根目录运行。现有 Python 环境的可编辑安装可能指向 D 盘旧副本，显式设置 PYTHONPATH 以保证子进程也加载当前版本。先前回归暴露了响应引用缺失、同义合并遗漏和下游 SourcePatch 顶层名称依赖，均已修正。Windows 使用 UTF-8 运行 Streamlit 测试。

```powershell
$python = (Resolve-Path ../.se-assignment1-stack-venv/Scripts/python.exe).Path
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = "$PWD;$PWD/assignment-1;$PWD/assignment-2/src;$PWD/assignment-3"
& $python -u -m pytest -q --tb=short -rs tests/test_assignment1_decision_policy.py tests/test_assignment1_p2.py tests/test_assignment1_resume.py
& $python -u -m pytest -q --tb=short -rs tests/test_assignment1_deliberation.py tests/test_assignment1_exploration.py tests/test_assignment1_revisions.py tests/test_budget_recovery.py tests/test_candidate_release.py tests/test_chat.py tests/test_condition_attestation.py
& $python -u -m pytest -q --tb=short -rs tests/test_acceptance_matrix.py tests/test_engineering.py tests/test_flow_graph.py tests/test_funnel_assumptions.py
& $python -u -m pytest -q --tb=short -rs tests/test_funnel_contract.py tests/test_human_funnel.py
& $python -u -m pytest -q --tb=short -rs tests/test_practical_review.py tests/test_project_build.py tests/test_review_provenance.py tests/test_ruling_delivery.py tests/test_semantic_integrity.py tests/test_signoff_gate.py tests/test_task_management.py tests/test_technical_report.py tests/test_trade_study_quote_grounding.py tests/test_windows_compat.py tests/test_workshop.py assignment-2/tests
& $python -u -m pytest -q --tb=short -rs tests/test_deliberation_v2.py
../.se-assignment1-stack-venv/Scripts/ruff.exe check $(git diff --name-only 98c6a7e -- '*.py')
git diff --check 98c6a7e
$compare = (Resolve-Path scripts/compare_deliberation_mock.py).Path
& $python $compare
Push-Location ../SE-Agents-v2-baseline
$env:PYTHONPATH = "$PWD;$PWD/assignment-1;$PWD/assignment-2/src;$PWD/assignment-3"
& $python $compare
Pop-Location
$env:PYTHONPATH = "$PWD;$PWD/assignment-1;$PWD/assignment-2/src;$PWD/assignment-3"
```

最终按上面顺序分组回归，分别通过 58、51、46、17、146、26 项。总计 **344 通过，1 跳过，0 失败**。其中原有 319 项，新增 26 项。唯一跳过为 tests/test_project_build.py 第 587 行，当前 Windows 用户没有创建符号链接权限。修改过的 Python 文件通过 Ruff，Git 空白检查通过。

新增测试覆盖模糊与详细输入、参考附件、重复候选与异议、重开边界、按角色失效、局部修改与振荡、技术与业务决策、无依据裁决、停滞、P0 预算不足、并发预留、重启、排除项与冻结规格。三种输入测试停在受控预算断点，全链路由现有集成测试和对照脚本覆盖。

## 风险与后续

- 分类与改写仍是确定性启发式，混合语义、否定语句和隐式取舍可能误分。下一步可用标注集测量误判，并让提案角色提供原文依据和用户可见后果。
- 角色路由可能使同一候选的不同专业需要额外调用。去重宁可保留缺少共同依据的近义项。过宽的共同字段如 approach 仍会触发多席复核，适合进一步按条款绑定。
- 议题延期与裁决有证据链，但程序不能证明每条自然语言理由充分。修订校验覆盖字段、来源、排除项和部分数值约束，仍需验证跨章节隐含逻辑。
- 运行指标是从调用、活动和黑板汇总的当前视图。历史版本不会回填新增元数据，归档和重启后的计数受保留记录限制。真实费用、长上下文质量、模型重试和网络错误需另做授权限额下的重复实验。
