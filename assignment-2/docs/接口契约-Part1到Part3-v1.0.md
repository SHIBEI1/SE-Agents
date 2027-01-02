# Part-1至Part-3接口契约 v1.0

本文为定稿。文档版本与数据格式分别管理。发送方按下表写入 `schema_version`，接收方按对应格式校验。

| 数据 | 格式版本 | 生产方与消费方 | 权威定义 |
| --- | --- | --- | --- |
| Design Spec | `0.1` | Part-1确认设计，Part-2导入 | [design_spec.schema.json](../contracts/design_spec.schema.json) |
| 编排交接清单 | `0.1` | Part-2导出，交接检查器读取 | [orchestration_handoff.schema.json](../contracts/orchestration_handoff.schema.json) |
| WorkflowTraceBundle | `1.0` | Part-3汇集工作台运行记录，面板和 CLI 展示或导出 | [schema.py](../../assignment-3/assignment3/observability/schema.py) |

设计与计划通过文件交接。Trace 从工作台数据库独立生成，既能观察未交付的任务，也能回看已结束的会话。交接包不包含完整 Trace。

## 1. Part-1交付设计规格

在「仅 Part-1」确认设计后下载 `design-spec.json`。下例可另存为同名 UTF-8 文件，供导入校验。

```json
{
  "schema_version": "0.1",
  "project": {"project_id": "campus-study", "project_name": "校园自习空间查询"},
  "spec": {"spec_id": "DS-001", "spec_version": 1, "title": "自习空间列表"},
  "requirements": [
    {"id": "R-001", "priority": "Must", "description": "展示自习空间",
     "acceptance": "给定两条空间记录，打开列表后显示两行，逐行列出编号、楼宇和更新时间。"}
  ],
  "modules": [
    {"id": "MOD-01", "name": "空间列表", "responsibility": "读取并展示空间记录",
     "requirement_ids": ["R-001"]}
  ],
  "interfaces": [],
  "constraints": ["只使用模拟数据"]
}
```

### 字段与转换

[工作台适配器](../../integration/spec_adapter.py)提供 `to_contract_v01(spec, *, project_id, spec_id, spec_version=1)` 和 `from_contract_v01(payload)`，调用 JSON Schema、[Part-2契约校验器](../src/orchestrator/contracts.py)及内部 `validate_spec`。工作台还执行内部模型的长度、数量、必需需求覆盖等约束。

| 外部字段 | 转换及校验规则 |
| --- | --- |
| `project`、`spec` | 项目标识和名称必填。规格编号以 `DS-` 开头，版本为正整数。内部标题取 `spec.title`。 |
| `requirements[]` | 至少一条。编号以英文字母开头，后续允许字母、数字、下划线和连字符，总长至多 40，类型内唯一。优先级取 `Must`、`Should` 或 `Could`。描述和验收条件均须有内容。 |
| `modules[]` | 模块引用已有需求。外部未提供模块时，工作台生成一个覆盖全部需求的 `MOD-01` 草案，交由用户确认。 |
| `interfaces[]` | `consumer` 对应 `source_module`，`provider` 对应 `target_module`。调用方须存在，被调用方可为 `null` 表示外部端点。 |
| `constraints`、`assumptions` | 约束数组必填，可为空。假设数组可省略。 |
| `extensions` | 保存 `overview`、`scope_hash`、`entities`、`flows`、`decision_context` 和按需求编号索引的 `verification_gaps`。其他扩展不参与内部模型赋值。 |

`design_contract` 检查当前确认指纹。导入的标准规格与确认设计相同时，保留来源编号、需求来源及第三方扩展，必要时补入已确认模块，再对脱敏数据计算哈希。单独转换为内部模型不会保留全部外部元数据。对条件性设计，工作台要求先完成验证。

### 导入与完整性

- 标准 JSON 和工作台导出的 `design-spec.md` 中的 `se-agents-design-v0.1` 代码块可直接反序列化，进入设计确认。若手工编辑 Markdown 正文，导入仍以代码块为准。普通文本由工作台模型整理。独立 CLI 另有 Markdown 表格与列表解析器，跨工具交换优先用 JSON。
- `content_hash` 可在初次输入时省略。规范化时补齐缺省的模块、接口数组，排除顶层 `schema_version` 和 `spec.content_hash`。对按键排序、无多余空白、保留 Unicode 的 JSON 取 UTF-8 字节，计算 SHA-256，写为 `sha256:` 加 64 位小写十六进制。工作台拒绝与重算值不一致的已提供哈希。独立 `import-spec` 输出规范化后的哈希。
- 模型内的确认指纹和交接格式哈希各自绑定自己的表示。修改设计须重新确认。哈希用于核对内容一致性，不能证明签署人身份。

## 2. Part-2交付编排结果

计划确认后，在「追溯与导出」下载标准交接包 ZIP。解压后的目录结构如下。

```text
handoff/
  manifest.json
  spec.json
  plan.json
  execution.json
  artifacts/
  reports/
```

| 文件 | 接收方读取的内容 |
| --- | --- |
| `manifest.json` | `artifact_type=orchestration_handoff`、`produced_by=homework2`、生成时间、项目、`input_ref`、`files` 和 `handoff`。目标为 `homework3`，`ready` 为布尔值。 |
| `spec.json` | 规范化规格。`spec_id`、`spec_version`、`content_hash` 必须与 `input_ref` 一致。 |
| `plan.json` | `plan_id`、`plan_version`、`tasks` 及排除 `plan_hash` 自身后计算的 `plan_hash`，规范化和摘要算法同上。 |
| `execution.json` | `run_id`、`run_status`、按任务编号索引的 `tasks`、`events`、`blockages`、`change_requests`。任务记录含 `status`、`attempts`、`artefacts`、`evidence`、`accepted_by`、`accepted_at`、`failure_reason`。 |
| `artifacts/`、`reports/` | 文件与证据以包内相对路径引用。工作台将产物写入 `artifacts/任务编号/文件路径`，有产出时生成 `reports/任务编号.json`。独立编排器可能按尝试次数再分目录。 |

`plan_contract` 输出的任务卡含 `id`、`name`、`type`、`owner`、`priority`、`module_ids`、`requirement_ids`、`depends_on`、`inputs`、`expected_artefacts`、`done_criteria`、`verification`、`estimate_days` 和 `task_version`。旧计划的 `outputs` 对应预期产物，`acceptance` 和测试要求组成完成标准。缺省负责人按类型推断，缺省验证要求人工核对。工作台按每日 8 小时换算工时。

[交接检查器](../../assignment-3/assignment3/handoff.py)核对输入引用、计划哈希、任务编号集合、全部规格需求覆盖及产物路径和 SHA-256。产物的 `sha256` 为文件字节摘要，不带前缀。工作台导出先核对原始产物摘要，再为脱敏后的归档字节计算摘要。

**判读结果**。检查成功说明通过了结构和一致性检查。`ready_for_acceptance=false` 表示仍为过程快照。工作台只有在所有任务均完成、对应当前计划的最后操作为人工验收，且代码、测试、文档任务具备所需产物和证据时才写入 `ready=true`。应用运行效果须另行验证。

## 3. Part-3 Trace Schema

`WorkflowTraceBundle` 顶层字段如下。需要 JSON Schema 时可调用 `WorkflowTraceBundle.model_json_schema()`。下表中记录列表为对象数组，按 `run_id` 区分来源。

| 字段 | 类型与语义 |
| --- | --- |
| `schema_version` | 固定字符串 `1.0` |
| `run_meta` | 当前运行元数据及参与汇总的 `runs`，构建可带来源 ID、版本与 `source_included` |
| `spans` | `SpanRecord[]`，按运行与 Span 标识定位活动或调用 |
| `activities`、`model_calls` | 活动和调用明细。含本地缓存复用记录，统计时按调用表计一次 |
| `chat_messages`、`decisions` | 对话及决定，保留执行者，区分人工、演示和自动决策 |
| `revisions_summary` | `run_id`、`revision`、`base`、`stage`。完整黑板留在数据库中 |
| `trace_matrix` | 需求、模块、任务、验收证据和缺口的关联视图 |
| `postmortem` | `PostMortemReport` 或 `null`，收集器生成时填充 |

`SpanRecord` 必含 `run_id`、`span_id`、`group`（`A1`、`A2` 或 `Build`）、`stage`、`title` 和 `state`。`parent_span_id`、`revision`、`started_at`、`finished_at` 可为空。时间戳单位为 Unix 秒。其余字段为 `duration_s`、`tokens_in`、`tokens_out`、`cached_tokens`、`calls` 和 `metadata`。

`PostMortemReport` 汇总 `total_duration_s`、`total_calls`、`total_tokens`、输入输出与缓存计量、`cache_hit_rate`、`top_stages`、`top_calls`、`rework_count`、`rework_paths`、`human_interventions`、`human_duration_s` 和 `root_causes`。版本差异由面板按选定快照另行计算。算法与历史兼容规则见[Part-3架构说明](../../docs/observability-framework.md)。

## 4. 从仓库根目录验证

将示例保存为 `design-spec.json`，将交接包解压到 `handoff`。把 `RUN_ID` 换成对应工作台的实际会话编号。

```bash
uv run python -m orchestrator import-spec design-spec.json --output normalized.json
uv run se-agents inspect-handoff handoff
uv run se-agents --data-dir data trace RUN_ID --format json
uv run se-agents --data-dir data trace RUN_ID --format markdown
uv run pytest -q tests/test_spec_contract_roundtrip.py tests/test_observability_cli.py
```

扩展数据放在允许的 `extensions` 中。当前契约只接受表中列出的版本。更新文档时须分别核对读写端、样例和测试，不能仅凭文档版号改写数据版本。
