# 人工引导式倒三角收敛

输入一个想法后，产品经理、用户研究员、技术架构师和质疑者分别构思方案。用户决定方向、价值偏好和首版功能。程序控制候选资格、轮次、预算、版本与交付条件。

[查看校园示例的逐轮界面文字、提交值、快照和最终规格](human-funnel-campus.md) · [验收与改动记录](human-funnel-validation.md)

[H3 范围基线、局部修复与离线回归](h3-scope-delivery.md)

## 从哪里开启

- Workbench 的「更多设置」中默认勾选「人工引导漏斗」。取消勾选可使用原有流程。「自主补全首版范围」独立控制前置澄清。
- CLI 的完整流程默认开启，传 `--no-human-funnel` 关闭。服务层保持向后兼容，直接创建 `RunConfig` 默认关闭。
- 启用条件为 `human_funnel=True`、`workflow_mode="full"`、`deliberation_mode="complete"` 且未开启 `evaluation_only`。开启时复用主线的委托裁决策略，关闭预算自动扩容。
- 只上传已有规格时，开启漏斗的入口直接转到规划。想法加参考附件保留主线的参考材料流程，关闭这三轮人工筛选。显式 planning、legacy、baseline、对照评估和已有项目构建沿用原路由。

## 工作流

```mermaid
flowchart TD
  I[输入] --> M{任务来源}
  M -->|已有设计规格| ED[工程设计与规格规范化]
  M -->|想法及参考附件或未启用| OLD[主线原流程]
  M -->|独立想法且启用| P[理解目标和约束，登记可推断假设]
  P --> Q{有不可推断的关键问题}
  Q -->|有| QA[澄清目标或实际授权] --> D
  Q -->|无| D[四个角色独立生成轻量方向]
  D --> S[按来源归组，语义去重和硬约束筛查]
  S --> A{可行方向数}
  A -->|零| B[保存局部成果和具体阻塞]
  A -->|唯一| L[直接锁定唯一方向]
  A -->|多个| H1[第一轮 保留一至三个方向]
  H1 -->|单选| L
  H1 -->|多选| C[只评审保留集合]
  L --> C
  C --> O[去重异议，按版本响应和复核]
  O --> R{有必要修订且仍有额度}
  R -->|是| V[同一编号局部修订并记录父版本] --> O
  R -->|否| F[复核可行性，评分与有限反馈]
  F --> E{统一候选资格}
  E -->|零| B
  E -->|唯一或已锁定| W[冻结方向和版本]
  E -->|多个| H2[第二轮 选择唯一方案] --> W
  W --> T[scope_refine 梳理流程、功能、数据和风险]
  T --> J{有实际产品分歧}
  J -->|有| H3[第三轮 一次提交取舍与功能增删延期]
  J -->|无| K[冻结首版范围]
  H3 --> K
  K --> G[裁决、生成草案、四角色签署]
  G -->|已确认硬缺陷且可修| V
  G -->|需证据或风险确认| ACK[补证或风险确认]
  ACK -->|复核| O
  ACK -->|无法通过| B
  ACK -->|满足条件| REQ
  G -->|通过| DRAFT[批量生成并保存草稿]
  DRAFT --> VAL{冻结范围校验}
  VAL -->|可修复| FIX[确定性修复或限额补丁] --> VAL
  VAL -->|核心问题未消除| B
  VAL -->|通过或仅有备注| REQ[冻结规格与来源追踪]
  REQ -->|有待核对假设| REVIEW[查看需求规格]
  REVIEW -->|逐条核对| ITEM[确认原文或修改本条，保存进度]
  ITEM -->|还有下一条| ITEM
  ITEM -->|已完成| REVIEW
  REVIEW -->|确认且满足条件| TR[技术报告]
  REVIEW -->|仍缺关键依据| HOLD[保留已确认规格，等待关键事实依据]
  HOLD -->|逐条提交依据| ACK
  REQ -->|无须人工核对且通过| TR
  TR --> ED
  ED --> CHECK{冻结与主线契约校验}
  CHECK -->|可修复缺项、编号或越界内容| PATCH[有上限的局部修正] --> CHECK
  CHECK -->|仍有核心冲突| B
  CHECK -->|通过| PLAN[任务拆解、评审、编辑和甘特图]
  PLAN --> OK[确认计划并校验交付]
  B --> CHANGE{有证据的单项变更申请}
  PLAN --> CHANGE
  CHANGE -->|人工拒绝| SAME[保留原冻结与等待点]
  CHANGE -->|人工批准| G
  LIMIT[模型调用前检查累计及分阶段预算] -->|额度不足| PAUSE[持久化消耗、风险和图检查点]
  PAUSE -->|显式增加累计上限| RESUME[从原节点恢复，复用缓存]
```

图中预算检查适用于每次模型请求。三个产品决定以外，主线仍可能要求确认待验证条件、风险或任务计划。用户可以随时结束并保留已有结果。

## 三轮接口

所有回答都提交当前请求的 `request_id`、`value` 和非空 `reason`。请求号包含任务号和黑板修订号。下面只列 `value`。

### 第一轮筛选

`funnel_directions` 展示方向、定位、用户、场景、价值、功能、成本、风险和推荐理由。优先核对关键假设、硬约束、目标覆盖和成本，再选一个差异较大的对照方向。推荐重用当前分析，不调用额外模型。

```json
{"option_ids":["OPT-001","OPT-005"],"excluded_ids":["OPT-004"],"preferences":"优先降低查找成本","excluded_features":["在线预约"]}
```

可回复「采纳推荐」或「选 1 和 4；偏好 低成本；排除 在线预约」。只选一个方向仍保留可行性与评审。只剩一个合格候选时程序沿用该选择，并在决策记录中标注 orchestrator。

### 第二轮选择

`select` 的 `rankings` 仅包含可行项，额外展示优势、不足、数据依赖、技术可行性及已解决和未解决的异议。程序依据同一个候选集合推荐、展示并验证输入。综合排名或帕累托关系影响推荐顺序，可行的非首选方向仍可选。质量门槛、未验证前提与签署条件仍在后续生效。

```json
{"option_id":"OPT-005"}
```

### 第三轮范围

`scope_refine` 在独立节点生成并保存一份 `ScopeDraft`。每个产品取舍包含 `decision_id`、功能名、标题、描述、选项、推荐项、依据及用户、成本、风险影响。每个选项都有不同的范围归属。程序剔除已排除功能和识别到的工程选型问题。没有实际取舍时直接按摘要冻结。

```json
{"choice":"accept","choices":{"D1":"B"},"required_features":["收藏"],"excluded_features":["评论"],"deferred_features":["导航"],"custom_decision":"优先考虑移动端"}
```

只发 `{"choice":"accept"}` 采纳所有推荐。可回复「D1=B；增加 收藏；排除 评论；延期 导航；优先移动端」。显式功能清单可以覆盖本轮默认归属。普通自由文本作为偏好保留，需要强制执行的功能应使用表单或上述结构化语法。第一轮锁定的排除项不能在第三轮直接改回。

### 第三轮之后核对需求规格

第三轮固定产品范围。需求规格包含假设时，工作台会展示草稿和「确认需求规格并继续」。可直接确认，或点「逐条核对待验证假设」。

1. 查看当前假设和进度，保留原文或直接编辑，点「确认本条并继续」。每次只保存一条，关闭后可以从下一条继续。聊天也可回复「确认」或「修改为 默认列出二十条结果」。
2. 全部处理后重新查看规格。已核对的表述显示在需求条目下方。确认整份需求规格时，系统核对最新文档指纹、冻结功能和来源映射。旧版本的确认请求会被拒绝。
3. 若仍有影响实施的事实前提，需填写来源和摘要。如已仍缺关键依据，可在历史任务中点「补充条件或调整方案」。原异议仍须独立复核。普通假设的表述确认不能代替授权或实测证明。

旧任务因冻结校验停在需求草稿时，从历史任务点击「复查草稿并核对假设」。系统保留三轮选择，按当前规则重新检查签署、冻结范围及原稿。对于只有一个有效设计决策且可按功能编号逐项对应的草稿，可在本地恢复需求追踪。真正违反排除项、缺少有效签署或无法确定来源的草稿仍保留阻塞原因。

服务接口沿用当前 `request_id` 和 `reason`。在方案或规格确认请求中提交 `{"action":"review_assumptions","snapshot":"当前文档指纹"}` 开始核对。每次 `funnel_assumption` 的 `value` 使用本次请求返回的 `ref` 和 `snapshot`。

```json
{"action":"edit","ref":"SPEC-2","snapshot":"本次请求的指纹","statement":"默认列出二十条结果。"}
```

保留原文时将 `action` 设为 `confirm` 并省略 `statement`。当 `needs_evidence` 为真时，还须提交 `source` 和 `excerpt`。完成后对新产生的 `requirements_confirm` 请求提交 `approve` 与新的 `snapshot`。

### 条件性规格：人工书面确认待验证条件

开启 `condition_attestation` 后，确认一份仍有待验证条件的需求规格时，流程不再直接停在「保留待验证条件」的 partial，而是停在 `condition_attest` 请求，请人逐条写下数据来源或授权的书面依据并签署确认人。

- 开启方式：Workbench「更多设置」的「人工书面确认待验证条件」（默认勾选）；CLI 完整流程默认开启，传 `--no-condition-attestation` 关闭；直接构造 `RunConfig` 默认关闭。仅在 `workflow_mode="full"` 且未开启 `evaluation_only` 时生效。
- 请求的 `payload` 含 `snapshot`（规格指纹）、`conditions`（待验证条件编号到说明的映射，来源于未通过的硬约束、未获支持的关键假设与未解决异议）和 `idea`。
- `value` 必须覆盖全部条件，无重复、无遗漏，`confirmor` 为 2 至 120 字。聊天可回复「确认人：姓名」加每行「条件编号 | 支持或反驳 | 来源 | 摘要」。

```json
{"snapshot":"当前规格指纹","confirmor":"课程验收老师","conditions":[{"ref":"OBJ-002","verdict":"supported","source":"平台方签字的接口授权书","excerpt":"已授权首版使用公开数据源。"}]}
```

提交后，程序只做三件事：把每条确认登记为 `Evidence` 并绑定到对应异议或假设（结论为 `supported` 的假设仍记为 `unverified`，必须由独立复核确认），登记一条 `actor` 为 human 或 demo 的 `condition_attest` 决策，清空旧硬约束筛查结果后交回 `review_revision` → `convergence_check` 复核链路。它不直接改写门禁状态：复核通过后，重新确认提案与重新生成的规格会得到 `execution_status="ready"`、`verification_conditions` 为空，流程继续进入后续阶段；若人提交的是「反驳」或依据仍不足，流程保持条件性规格或停在 partial，不会放行。`actor` 不是 human 或 demo 的提交会被拒绝。

## 程序约束

- `Deliberation.funnel_state` 是范围状态。初始集合来自归组后的候选，原始作者和去重关系在 claims、events、semantic_relations 和 merged_into 中。每次缩小都登记版本、时间、活动集合、冻结状态、范围表和决策引用。程序在节点读取与提交时验证快照、白名单和集合关系。首次提交后禁止补充发散、融合、候补评审和普通退回原始需求。
- 唯一方向和版本只以 `Deliberation.frozen_option/frozen_version` 为准。同方向修订保留原编号、定位、用户、场景、旧版本及父版本。已解决项没有新的关联依据时不重复复核。P0 阻止放行，P1 可定向修订或裁决并记录风险，P2 和偏好建议不构成硬阻塞。
- 每个首版功能名规范化后生成固定的 F 开头编号，复用现有需求 ID 和模块引用。模型上下文包含首版、排除和延期功能、方向、版本、硬约束及决策号。已签署且无阻塞时自动确认，条件性规格仍禁止直接进入实施。
- 必需需求的 ID、名称、Must 优先级、数量、方案标题、方案编号与版本、决策引用和硬约束均要匹配。模块覆盖、基线指纹、来源追踪和任务引用沿用主线校验。另对技术报告、接口、模块、验收和交付任务文本检查越界。缺项和名称完全相同的错误编号可以局部修正，冲突或超限保存草稿并标记 partial。
- `original_quote` 严格核对同一候选当前版本的设计或异议原文，`interpretation` 独立记录。旧 `basis_quote` 保留格式、有限改写及重组容错。数字、比较符、约束和否定敏感文本禁止宽松匹配。错误来源、过期版本、错误的显式引用不能改变评分或立场。无效反馈保留原评分。
- 历史黑板可按新增字段默认值读取。旧漏斗缺少结构化快照时从已有选择和版本重建，旧自由文本仅作为偏好保存。历史数据无法证明的功能范围不自动签署。

## 变更与恢复

当前流程允许在冻结后的待确认节点或非预算阻塞点申请变更。Workbench 展开「已冻结范围与变更申请」。CLI 可执行 `python -m integration.cli reopen 任务号 change.json`，或调用 `service.execute(run_id, reopen=change)`。以下为示意文件，使用 show 中最新修订号。

```json
{"revision":30,"cause":"user_change","evidence":"用户明确要求首版提供纠错反馈","target":"required_features","name":"提交纠错反馈"}
```

原因只允许 user_change、infeasible、hard_constraint、feature_conflict。target 为 required_features、excluded_features、deferred_features 或 direction。改选方向只能指定第一轮保留、已评审且仍可行的候选编号。界面显示受影响决策和依据，另行回复「批准」或「拒绝」。申请不能自行批准。拒绝保留冻结，批准只调整指定项，旧稿保留在修订历史中，再做签署和规格校验。默认最多处理两次申请，拒绝也计入历史。

| 配置 | 默认行为 |
| --- | --- |
| funnel_target / max_initial_options_per_role | 8 个方向上限，每角色至多 2 个，允许少于目标 |
| max_review_candidates | 原自动流程的评审上限。人工选择固定 1 至 3 项 |
| max_negotiation_rounds / max_stalled_rounds | 3 / 2。主线实用评审模式实际最多 1 轮 |
| max_option_revisions / max_score_rounds | 每个候选最多修订 2 次，评分含首评最多 2 轮 |
| max_scope_repairs / max_reopens | 默认 2 / 2，设为 0 可关闭。范围补丁按当前基线累计，每次预估上限由 scope_patch_tokens 控制 |
| max_calls / max_tokens / max_seconds | 服务默认 48 / 160000 / 1800。工作台和完整 CLI 默认 100 / 800000 / 1800 |
| stage_budgets | 问题、发散、协商、评分签署、单方案细化、规格可分别限制。细化默认 3 次、30000 Token |

`python -m integration.cli show 任务号` 查看阶段、累计调用、输入输出 Token、重试、耗时、快照与暂停原因。恢复用 `python -m integration.cli resume 任务号 --revision 当前修订号 --limit 新累计上限`。新上限包含已使用的额度，不能重置计数。并发请求按保守估算预留额度，可能在实际用量低于上限时暂停。模拟用量仅用于回归比较。
