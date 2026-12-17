# 需求—设计—任务—测试验收矩阵

对照老师推荐的 SE-group1 评审意见，本仓库已有的分歧处理、同版本评审（候选版本、签署哈希、评审绑定）、
计划覆盖校验（`validate_plan` 要求必需需求有模块承接、开发任务以及测试或人工验收任务）保持不变。
本轮补齐的是「设计规格 → 任务 → 验收证据」的可核对视图：此前工作台只有任务列表和执行看板，
没有一处按**需求编号**汇总每条需求由哪些任务承接、验收是否真正发生。

## 计算规则

实现位于 `integration/acceptance.py`，只读黑板，不改变工作流状态。

| 需求验收状态 | 判定 |
| --- | --- |
| 已验收 `verified` | 该需求关联的测试或人工验收任务全部为 `done` |
| 验收未通过 `failed` | 任一验收任务为 `failed` |
| 验收受阻 `blocked` | 任一验收任务或其开发任务为 `blocked`，且尚未全部验收 |
| 验收中 `in_progress` | 任一相关任务处于 `running`、`review` 或 `done`，但尚未全部验收 |
| 待验收 `pending` | 相关任务均未开始 |
| 缺少验收任务 `uncovered` | 没有关联的 `test` 或 `human` 任务 |

- 验收任务口径与 `integration/planning.py` 的 `validate_plan` 一致：`kind` 为 `test` 或 `human` 的任务计入验收，其余任务计入开发覆盖。
- 任务状态取自 `Engineering.tasks`，任务 `done` 意味着已经过独立审查或人工签收，代码生成提交不算验收完成。
- `matrix(engineering)` 返回 `rows`、`summary`、`gaps`、`complete`。`complete` 仅在每条需求都处于 `verified` 时为真；`gaps` 列出缺少验收任务、验收未通过和受阻的需求。
- 任务验收证据（`TaskProgress.evidence`）按需求汇总展示，便于核对「需求 → 模块 → 开发任务 → 验收任务 → 证据」整条链路。

## 可见位置

- 工作台任务计划页的「追溯与导出」标签页：显示验收矩阵、验收进度和缺口提示，并可下载 `acceptance-matrix.md`。
- `se-agents export --format markdown`：任务计划导出的 Markdown 在排期表后追加同一份矩阵（`integration/reporting.py`）。
- 测试：`tests/test_acceptance_matrix.py` 覆盖待验收、验收中、已验收、未通过、受阻、缺少验收任务、无计划及导出拼接。

## 与评审意见的对应

| 评审建议 | 仓库现状 | 本轮 |
| --- | --- | --- |
| 统一阶段门禁 | 已有问题门槛、可行性筛查、收敛检查、签署门槛、需求/设计/计划确认指纹、计划评审与验收状态机 | 未改动，保持既有门禁语义 |
| 同版本评审、旧评审失效 | 候选版本、签署哈希、评审绑定、`archive_reviews`、过期确认拒绝 | 未改动 |
| 问题分流与人工提问预算 | `decision_policy` 分级、`autonomous_intake`、待验证条件书面确认节点 | 未改动 |
| 需求—设计—任务—测试追踪 | 规格模块追溯、计划校验、需求来源追踪 | 新增按需求的验收矩阵与缺口提示 |
| 自动返工与独立复核 | 任务 `submit → review → accept/reject`、独立静态检查 | 未改动；矩阵接入任务验收状态 |
| 真实验证与离线测试分离 | 既有 mock/真实脚本与预算记录 | 未改动 |
