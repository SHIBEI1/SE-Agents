# Part-3 · 全流程可观测框架设计与原型实现

## 1. 设计目标与边界

当任务停在验收前，使用者需要知道哪项依赖尚未完成、对应哪版设计、哪些调用失败后又恢复，以及谁确认了当前结果。原型保留三类互补证据。活动记录回答“发生了什么”，调用记录回答“花了多少时间和 Token”，黑板快照回答“产物发生了什么变化”。

| 观测范围 | 主要对象 | 对应视图 |
| --- | --- | --- |
| A1 方案论证 | 候选版本、角色评分、异议、决策、需求与设计规格 | 多维评分、辩论关系、版本演化、决策详情 |
| A2 任务编排 | PM 拆解、计划复核、任务依赖、执行状态和人工验收 | 任务 DAG、关键路径、甘特图、执行看板 |
| Build 下游演示 | 关联报告、文件生成与修复、测试、发布 | 构建节点、文件状态、时间线与验收记录 |

Part-3的面板在三个工作流入口均可使用。独立Part-2程序通过标准文件交接，独立数据库中的事件不会自动进入工作台 Trace。仅有交接包时可以核对产物，无法还原完整讨论过程。

## 2. 数据流与控制边界

```mermaid
flowchart TD
    A["Part-1 · 多体讨论与规格确认"] -->|Design Spec| B["Part-2 · PM 分解与编排"]
    B -->|确认方案后可选| C["Build · 项目生成与验收"]
    A --> W["工作流、模型与任务执行埋点"]
    B --> W
    C --> W
    W --> S[("SQLite · workshop.sqlite")]
    S -->|Store 查询| T["collector · 关联会话与 Span"]
    S -->|两个黑板快照| D["diff · 版本差异"]
    S -->|活动、调用与当前黑板| G["flow_graph · 全局画布"]
    T --> P["postmortem · 指标与诊断"]
    T --> U["可观测面板"]
    P --> U
    D --> U
    G --> U
    P --> E["脱敏导出 · Trace JSON / Markdown"]
    U -.->|用户明确操作| X["Service · 工作流控制"]
    X --> W
```

[工作流](../integration/workflow.py)记录阶段和输入版本，[模型层](../integration/models.py)记录请求、用量和结果，[任务执行](../integration/task_execution.py)与[构建模块](../assignment-3/assignment3/project.py)提供任务和文件上下文。[Store](../integration/storage.py)保存业务状态。LangGraph 检查点用于继续执行，复盘只读取已记录的数据。

[面板](../assignment-3/assignment3/observability/panel_ui.py)按需读取当前标签。运行中使用 `st.fragment(run_every="1s")` 刷新内容，画布容器留在刷新片段外，避免每秒重置视角。停止、恢复、派发由按钮触发原有服务回调。待答问题和验收仍在主区核对，模拟会话的任务队列仅供查看。

## 3. SQLite 数据模型与兼容

`runs.id` 是会话标识。`revisions` 按 `(run_id, revision)` 定位不可变黑板，`base` 标记基准版本。`list_revisions` 只取版本、基准与阶段，选择版本后才读取对应黑板。

| 表 | 扩展列与 SQLite 类型 | 用途 |
| --- | --- | --- |
| `calls` | `started_at REAL`、`finished_at REAL` | Unix 秒。未结束或历史请求可缺失时间 |
| `calls` | `span_id TEXT`、`subject TEXT` | 调用所属 Span 与具体对象，如角色、任务或文件 |
| `activities` | `span_id TEXT`、`parent_span_id TEXT` | 将多个状态事件聚合为一次操作，关联父阶段 |
| `activities` | `revision INTEGER`、`metadata TEXT` | 活动发生时的版本和 JSON 上下文，如输入版本、动作、返工原因 |

Store 初始化通过 `PRAGMA table_info` 检查已有列，只对缺失列执行 `ALTER TABLE ... ADD COLUMN`。旧行保留原值，无须重建数据库或重写 [sessions.json.xz](../integration/demo_data/sessions.json.xz)。`Store.trace_bundle` 汇集会话元数据、活动、含缓存的调用、消息与版本摘要，脱敏后交给收集器。

## 4. Span 归因与跨会话关联

1. **定位阶段**。阶段事件建立 Span。子活动未明确给出父标识时，Store 取该会话最近的阶段 Span。调用优先使用显式 `span_id`。
2. **关联对象**。缺省时，在当前阶段内按 `subject` 寻找最近的运行中文件生成或修复事件，找不到则归到阶段。相同路径在不同阶段、不同会话中分别统计。工作台使用 `(run_id, span_id)` 定位一条 Span。
3. **计算耗时**。[收集器](../assignment-3/assignment3/observability/collector.py)合并同标识事件，以阶段切换、等待或结束事件确定边界。时间齐全时取非负时间差，运行中阶段可用当前时间估算，缺少边界时回退到已知调用耗时。父阶段和子文件可能重叠。
4. **兼容历史记录**。缺少标识时生成 `run_id:event:序号` 或 `run_id:call:序号` 用于本次投影。画布可将未命中 Span 的请求补入仅出现一次的同名阶段。没有足够证据时保留独立调用，避免把旧请求分配给错误的并行文件。
5. **限定关联版本**。从来源会话查询时，收集匹配当前版本的最近构建。从构建查询时，仅当来源仍存在且当前版本等于记录的 `source_revision` 才合并，结果由 `source_included` 标明。相同 `id`、`kind`、`answered_at` 的决定去重。合并时需求追溯矩阵来自来源黑板。

例如同一阶段并行生成两个文件，查看某文件的修复耗时时，先按会话和父阶段缩小范围，再核对文件 `subject` 与修复 Span。若仅按阶段名汇总，容易把另一文件的调用也算入。排查时应同时保留失败尝试和后续成功尝试。

## 5. 回放、差异与复盘指标

在「追溯复盘」先选会话，再选起止版本。`diff_revisions` 按领域 ID 建立索引，比较候选、异议、需求、模块和任务。每类返回 `added`、`removed`、`changed`，变更项包含 `before` 与 `after`。任务包含排期和执行状态。`closed_objections` 只列出由未关闭转入成功关闭集合的异议，删除记录不计作关闭。面板可按需求或任务编号继续检查来源、设计、测试和验收证据。

回放只比较快照，不会触发模型、修改审批或重新派发任务。Trace JSON 只含版本摘要，离线精确对比仍需访问对应数据库。不同会话的版本号不能直接相减。

| 指标 | [复盘算法](../assignment-3/assignment3/observability/postmortem.py)与解释 |
| --- | --- |
| 运行时长 | 汇总参与会话的运行秒数。并行调用的累计时长可能超过运行时长，不能把所有嵌套 Span 时长相加 |
| 调用及 Token | 从 `model_calls` 计数，排除 `status=cached` 的本地复用。优先用返回的总 Token，否则取输入加输出。未返回的分项按零汇总，不能据此认定没有费用 |
| 缓存命中率 | 供应商缓存输入 Token 除以输入 Token，分母为零时记零。与本地结果复用分开统计 |
| 瓶颈 | 阶段和请求分别按耗时降序、Token 降序取前五。缺少阶段耗时时使用调用累计时长 |
| 返工 | 识别修订阶段、已定义的回退边、返工标记、文件修复开始和任务重试或退回。保留来源、目标、对象、原因及版本 |
| 人工介入 | 统计人工决策和标记为人工的任务活动。等待事件无法与全部介入配对时，`human_duration_s` 为 `null` |
| 故障线索 | 汇集调用诊断、失败或阻塞活动、范围阻断项及运行错误。同会话同任务后续成功时标注 `recovered`。线索需要结合版本和日志核实 |

## 6. 导出与验证

在仓库根目录执行。把 `RUN_ID` 替换为已有会话编号，`data` 指向包含 `workshop.sqlite` 的工作区。

```bash
uv run se-agents --data-dir data trace RUN_ID --format json
uv run se-agents --data-dir data trace RUN_ID --format markdown
```

[CLI](../integration/cli.py)以只读方式打开源库，通过 SQLite backup 创建含已提交 WAL 记录的临时快照。在副本初始化 Store 并执行兼容迁移，避免服务启动恢复逻辑影响原任务。JSON 保留结构化证据，Markdown 适合课堂讲解。两种格式均经 `integration.secret_guard.redact_secrets` 处理。脱敏覆盖已配置密钥，分享前仍需核对业务正文和个人信息。字段见[接口契约 v1.0](../assignment-2/docs/接口契约-Part1到Part3-v1.0.md)。

### 课堂演示与验收

1. 按[Part-3启动说明](../assignment-3/README.md)打开内置聊天软件编排样例。查看候选评分和异议，再到任务图选中一张卡，核对需求、模块与完成标准。
2. 打开全局流程图，搜索同一任务，切换分组并查看关键路径。运行观测中按阶段筛选调用。若旧记录没有精确时间或 Span，说明降级归因的边界。
3. 选择同一会话中任务计划生成前后的版本，检查新增任务，再用需求编号核对验收证据。切换构建样例，查看文件修复与关联来源版本。
4. 对同一编号分别导出 JSON 与 Markdown，核对调用数和返工路径。可用下列离线测试复查迁移、归因、版本差异、脱敏、CLI 和图表。

```bash
uv run pytest -q tests/test_observability_store.py tests/test_observability_postmortem.py tests/test_observability_cli.py
uv run pytest -q tests/test_flow_graph.py tests/test_visual_components.py tests/test_spec_contract_roundtrip.py
```
