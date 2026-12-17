# 人工漏斗改造与验收记录

2026-12-17 · [工作原理与接口](human-funnel.md) · [校园示例和完整请求文字](human-funnel-campus.md)

## 人工书面确认节点补充验收

在 `homework1` 快照基线上增加 `condition_attestation` 节点：确认仍有待验证条件的需求规格时，流程停在 `condition_attest` 请求，请人逐条写明数据来源或授权的书面依据并签署确认人。操作与请求格式见[条件性规格：人工书面确认待验证条件](human-funnel.md#条件性规格人工书面确认待验证条件)。

| 改动文件 | 内容 |
| --- | --- |
| integration/schemas.py | `RunConfig.condition_attestation`（默认关闭）、`uses_condition_attestation`、`Decision.kind` 增加 `condition_attest` |
| integration/human.py | `validate_answer` 校验快照、确认人（2 至 120 字）、逐条结论与来源/摘要，必须覆盖全部条件且不得重复 |
| integration/workflow.py | `condition_attestation` 节点及 `requirements_confirm` 到它的条件边；确认结果作为证据登记后交回 `review_revision` → `convergence_check`，不直接改写门禁 |
| assignment-1/assignment1/chat.py | 该请求的中文问题文本、自然语言应答解析（「确认人：姓名」加每行「编号 | 支持或反驳 | 来源 | 摘要」）与结构化回复还原 |
| integration/app.py、integration/cli.py、integration/presentation.py | 工作台逐条确认表单与默认勾选的设置项；CLI 完整流程默认开启、`--no-condition-attestation` 关闭；演示样例与阶段标题 |
| tests/test_condition_attestation.py | 4 项测试：人工书面确认后解除条件并进入后续编写阶段；反驳不得放行；字段与逐条覆盖校验；聊天应答往返 |
| scripts/run_full_e2e.py、docs/human-funnel.md | 贯通脚本补该请求的书面应答与开关；工作原理文档 |

关键行为：`actor` 必须是 human 或 demo，代理不能代替签署；结论为 supported 的假设仍记为 `unverified`，须由独立复核确认；旧硬约束结论清空后重判。端到端测试中，确认后流程重新确认提案与规格，新规格 `execution_status="ready"`、`verification_conditions` 为空，并实际调用后续 `report_scope`；提交「反驳」时流程停在 partial，收敛不通过，后续阶段未被调用。未开启该开关时，条件性规格仍按原逻辑停在 partial。

本次完整测试 `313 passed, 1 skipped`（649.37 秒），跳过项仍为 Windows 符号链接权限用例；`ruff check .` 全部通过。本轮未重跑真实模型贯通（本地未配置 `DEEPSEEK_API_KEY`），真实模型下的书面确认效果待配置密钥后运行 `scripts/run_full_e2e.py` 复核。

## 需求规格确认补充验收

在三轮漏斗版本 `86c6c62` 上，`ebf8007` 增加了逐条核对假设和恢复需求草稿的入口。下方基线、文件清单及 305 项回归结果记录首轮交付。新增操作见[第三轮之后核对需求规格](human-funnel.md#第三轮之后核对需求规格)。

| 新增文件 | 职责 |
| --- | --- |
| assignment-1/assignment1/assumption_review.py | 分离普通规格假设和待补证事实，保存新旧表述、证据与版本引用，重建符合条件的旧稿追踪 |
| tests/test_funnel_assumptions.py | 覆盖顺序确认、编辑、过期请求、禁止越界、旧稿恢复、条件性规格复核和工作台实际按钮 |

本次还更新了 `integration/engineering_ui.py` 的逐条状态显示。沿用原来的签署、需求追踪、预算和审批接口。恢复测试在暂停任务的数据库副本上执行，复查后依次核对五项，修改其中一项，确认按钮可以使用。另一次服务层回放验证了新版需求指纹和批准记录。原有六项必需功能保持不变，恢复到确认未增加模型调用。未向原任务提交模拟回答。

本次完整收集 310 项。按测试文件分成五组执行 pytest，各组退出码均为 0，通过数依次为 51、45、82、66、65。共 309 通过、1 跳过、0 失败、0 错误，并行耗时 208.57 秒。跳过项仍为 Windows 符号链接权限用例。早一轮发现上传规格流程的按钮名称发生变化，限定新文案只用于漏斗后，全量复测通过。Ruff 全仓检查及 Git 空白检查均返回 0。

## 基线和边界

在可见的本地 Git 检出和工作树中未找到 WorkBuddy 的同名分支。D 盘的 SE-Agents-main 为无 Git 元数据的目录。独立克隆 SHIBEI1/SE-Agents 后，以 `071176fe5d7050c62c4c2b5ee212b7df544051e0` 为基线创建 `fix/human-funnel-rebased`，按提交顺序移植 `969949f`、`d488fe3`、`fb35e06`、`967acb06b94d91b8d0367debfd4a183dccf2abf4`。本地移植提交为 `56b6781`。Workbench 设置冲突按主线统一输入入口解决。未使用旧的模式选择器。未修改其他检出，也没有推送、合并或创建 PR。

原先存在以下可复现问题。

1. 首轮推荐直接取前两项。仅写入 shortlist 不能约束后备候选、融合、全量复核和手动选回。
2. 控制器推荐和前端列表使用不同资格规则，第二轮还允许把已淘汰编号从淘汰列表移除。
3. select 直接进入 decision_gate。第三轮只有通用说明、取舍标题和空备选。选择结果混写进 design_clarify，不能据此校验首版功能。
4. 原打分校验可能将「首版不支持在线预约自习座位」和「首版支持在线预约自习座位」当成同一依据。异议文本也没有按版本限定。
5. 原测试没有断言最终状态、逐轮真实快照或后续排期。在早期节点触发三个问题之后，即使规格生成失败也可能通过。

## 改动索引

以下路径均相对仓库根目录。

| 文件 | 职责 |
| --- | --- |
| assignment-1/assignment1/funnel.py | 轻量推荐、候选收缩、快照断言、产品取舍、冻结验证与修正、变更策略 |
| assignment-1/assignment1/convergence.py | 活动集合交集、统一候选资格及推荐 |
| assignment-1/assignment1/phases.py | 屏蔽锁定后的融合和补充，限定复核集合 |
| assignment-1/assignment1/negotiation.py | 同编号版本谱系、定位保护、修订计数及已闭环异议复用 |
| assignment-1/assignment1/traceability.py | 精简规格上下文，给决策快照追加人工决策编号 |
| assignment-1/assignment1/trade_study.py | 当前版本引用来源、敏感文本匹配、重评前验证和审计落库 |
| assignment-1/assignment1/chat.py | 展示真实方向和比选详情，解析选择、批量取舍、意见与审批 |
| integration/schemas.py | 模式开关、限额、取舍、范围状态、快照和兼容默认值 |
| integration/workflow.py | LangGraph 条件路由、细化、恢复、审批、签署及规格交付关卡 |
| integration/human.py | 绑定请求号、校验选项和范围冲突，要求明确的审批结果 |
| integration/service.py | 区分输入来源、限制预算自动增长，校验当前修订并转入变更审批 |
| integration/app.py | Workbench 开关、批量选择表单、范围摘要、变更申请和审批 |
| integration/cli.py | 保留完整流程参数，支持漏斗开关、变更申请和阶段统计 |
| integration/budgets.py | 将单方案细化纳入独立预算 |
| integration/models.py | 模型输入与缓存绑定冻结状态，兼容实测的非业务附注，保留调用计量 |
| integration/prompts.py | 轻量发散、产品取舍、原文与解释分离、冻结功能映射 |
| integration/storage.py | 读取持久化用量，汇总各阶段调用、输入、输出、耗时和重试 |
| integration/presentation.py | 节点与决策的展示名称 |
| integration/reporting.py | 在导出规格中列出首版范围与人工决策号 |
| integration/mock.py | 按选中方向生成离线取舍，按冻结清单贯通技术报告、规格和计划 |
| scripts/funnel_sample.py | 默认离线的限额校园样例，可显式指定真实配置 |
| scripts/diag_score_feedback_output.py | 随原分支移植的评分响应诊断脚本 |
| scripts/verify_score_feedback_real.py | 随原分支移植的独立真实评分验证脚本，本次未另行调用 |
| scripts/run_real_sample.py | 原分支样例，保留兼容。本次限额试验使用 funnel_sample.py |
| tests/test_assignment1_exploration.py | 随移植更新错误消息匹配，仍要求无依据改分抛错 |
| tests/test_trade_study_quote_grounding.py | 旧改写容错和否定、数字、单位、比较、约束回归 |
| tests/test_human_funnel.py | 原分支的三轮、收缩和关闭开关测试 |
| tests/test_funnel_contract.py | 实际图快照、恢复、工作台、变更、硬阻塞、范围修复和任务交付 |
| assignment-2/src/orchestrator/cli.py | Ruff 排序并移除未用导入 |
| assignment-2/src/orchestrator/dashboard.py | Ruff 对导入排序 |
| assignment-2/src/orchestrator/templates/models.py | Ruff 删除未使用的 field 导入 |
| assignment-2/tests/test_engine.py | Ruff 调整导入分组 |
| integration/demo_data/marketplace/smtp.py | Ruff 调整导入顺序 |
| docs/README.md | 团队文档索引 |
| docs/human-funnel.md | 原理、流程图、接口及配置 |
| docs/human-funnel-campus.md | 离线运行逐轮记录与交付规格 |
| docs/human-funnel-validation.md | 改动与验收证据 |

独立任务二原型的四处导入调整仅为满足仓库全量 Ruff 校验。未改任务二算法、任务三源码或主线的规格与任务字段定义。

验收前再次通过 `git ls-remote` 核对，远程 main 和评分分支仍分别指向 `071176f`、`967acb0`。本地 `git merge-base --is-ancestor origin/main HEAD` 返回 0。导入清理单独提交为 `4b21426`，漏斗实现和回归测试提交为 `6de9ce6`。

## 自动化验收

在 Windows、Python 3.11.18 的独立项目环境中运行到进程退出。完整日志保存在本机的 `data/validation/funnel-acceptance.log` 和 `data/validation/ruff.log`，不提交含机器路径的日志。

| 检查 | 实际结果 | 退出码 |
| --- | --- | --- |
| pytest 9.2.0 全量运行 | 收集 305 项，304 通过，1 跳过，0 失败，0 错误。549.20 秒 | 0 |
| Ruff 0.17.3 全仓检查 | All checks passed! | 0 |
| Git 差异空白检查 | 无错误 | 0 |

唯一跳过的用例是 `tests/test_project_build.py:587` 的目录符号链接参数。当前 Windows 用户创建符号链接触发系统错误 1314。在沙箱外单独复测同一参数也跳过。普通目录冲突分支通过。未添加跳过条件，未出现临时目录清理或 teardown 异常。

早期回归曾返回 1。工作台遗漏第三轮决策名称，已补充展示映射。进程锁测试的子进程从旧环境加载 D 盘代码，已用锁文件重建独立环境。最终全量运行中 `test_windows_compat.py` 的 9 项和 `test_workshop.py` 的 7 项全部通过。工作台交互采用 Streamlit AppTest 与模拟提供方。回归覆盖规格上传直达规划、任务拆解、甘特图编辑、旧流程和评估开关，不涉及真实项目部署。

| 验收内容 | 对应证据 |
| --- | --- |
| 三轮完整执行，选 2 至 3 项，非推荐可行项，候选子集与决策追踪 | test_real_snapshots_resume_non_top_and_handoff，test_funnel_triggers_three_human_decisions |
| 单选跳过，禁止融合和选回，阻塞项过滤，全不可行停止 | test_single_skip_guards_and_grounded_change，test_blocked_and_nonrecommended_eligibility，test_no_choices_and_all_unviable，test_all_fail_hard_constraints_and_scope_rebind |
| 真实备选，一键采纳，单项变更，必需、排除及延期集合冲突 | test_workbench_three_forms，test_real_snapshots_resume_non_top_and_handoff |
| 规格漏项、越界、版本、修正上限和任务引用 | test_spec_repair_or_stop 的五组参数，test_all_fail_hard_constraints_and_scope_rebind |
| 拒绝和批准变更、最小影响范围、次数和历史数据读取 | test_controlled_reopen，test_explicit_direction_reopen_and_legacy_read |
| 人工恢复、限额恢复、开关关闭、上传规格与排期 | test_resume_budget_exhausted_and_upload_skip，test_funnel_disabled_keeps_legacy_behavior，test_upload_design_and_edit_gantt_in_workbench，test_spec_to_planning_persists_and_uses_pm |
| 引用反转、单位、版本、来源和合法解释 | test_trade_study_quote_grounding.py，test_single_skip_guards_and_grounded_change，test_pareto_and_reassessment_use_real_evidence_and_leave_unknown_scores |

### 本地复现

使用锁文件对应的 Python 3.11 环境。在含中文路径的 Windows 上，若 Python 3.11 用系统代码页读取 uv 的可编辑安装 .pth 出现解码错误，可使用纯英文检出路径。本机仅对新建的 .venv 将四条可编辑路径改为等价的相对路径。未改其他环境。

```powershell
uv sync --locked
& ./.venv/Scripts/python.exe -X utf8 -m pytest --tb=short -ra
& ./.venv/Scripts/python.exe -m ruff check .
& ./.venv/Scripts/python.exe -X utf8 scripts/funnel_sample.py
```

样例保存在本地被忽略的 data/funnel_sample 目录，工作台或 CLI 使用该数据目录即可读取。真实验证只加载项目旧副本的已有配置，未复制密钥。

本次使用以下只读命令复查两个运行的持久化结果。离线运行在修订 31 完成编排，真实运行在修订 10 停于定向评审。新检出需要先执行样例并替换为本地运行编号。

```powershell
& ./.venv/Scripts/python.exe -X utf8 -m integration.cli --data-dir data/funnel_sample show cd7dce0470f6
& ./.venv/Scripts/python.exe -X utf8 -m integration.cli --data-dir data/funnel_sample show 414c2aee9822
```

## 真实模型结果

DeepSeek 运行 `414c2aee9822` 使用合成校园想法，限制为累计 48 次、150000 Token、900 秒，禁用自动扩额。第 12 次调用时，独立发散被额外的 approach_summary 等字段阻断。为实际返回格式增加有限兼容并从同一任务恢复。共生成 8 个候选，6 个进入展示，模拟用户采纳真实推荐，保留 OPT-002、OPT-006，排除在线预约。黑板保存首轮决定 DEC-002，在定向评审时触发预算保护。最终状态 partial，修订 10，未到第二、三轮或设计交付。

| 阶段 | 调用 | 输入 Token | 输出 Token | 合计 | 各调用耗时之和（秒） | 相同任务重试 |
| --- | --- | --- | --- | --- | --- | --- |
| 问题理解 | 6 | 12862 | 10897 | 23759 | 48.094 | 1 |
| 独立发散与筛查 | 10 | 40264 | 18367 | 58631 | 114.498 | 3 |
| 定向评审 | 4 | 15002 | 2188 | 17190 | 16.657 | 1 |
| 总计 | 20 | 68128 | 31452 | 99580 | 179.249 | 5 |

用量来自 SQLite 调用回执，包含无效输出。并行模型请求的耗时之和不能等同于墙钟时间。重试按相同任务键重复出现计数。本次有六次无效输出，最后一条未成功重试的请求同样计入用量。控制器会预留正在并发请求的额度，以及必要评分和签署的额度。实际消耗未达到 150000 时也可能拒绝启动下一次请求。

后续针对此次暴露的额外假设编号和过长发散上下文做了调整，只通过本地回归验证。未另开付费任务。真实模型贯通第三轮与设计交付仍待验证。

实际进入第一轮的六个方向如下。两项保留方向主要区别在于如何维护和核对信息。OPT-001、003、005 对人工整理时间表的依赖接近，说明语义去重后仍可能出现相似方案。

| 候选 | 模型生成的方向名称 | 首轮结果 |
| --- | --- | --- |
| OPT-001 | 公开时间表驱动的单校区匿名查询页 | 归档 |
| OPT-002 | 开放状态加可进入说明的移动查询页 | 保留 |
| OPT-003 | 单校区人工整理公开开放时间表（查询闭环基线） | 归档 |
| OPT-004 | 开放状态 + 可进入说明与低频人工拥挤标注 | 归档 |
| OPT-005 | 移动优先·开放与可进入说明查询（人工整理公开时间表） | 归档 |
| OPT-006 | 可追溯刷新：公开页面同步 + 人工复核的开放状态查询 | 保留 |

## 风险和合并判断

- 结构化需求 ID、名称、版本和引用按确定性规则核验。自由文本的同义改写、复杂双重否定、跨句冲突和单位换算仍有误判可能。自动修正只处理明确缺项和可唯一对应的编号，其余冲突保留草稿等待处理。
- 自然语言偏好不会自动升级为强制功能，更改强制范围应提交明确的功能字段或使用表单。变更证据的真实性由审批人判断。
- 兼容读取历史数据不代表旧自由文本能恢复全部结构化决定。没有 WorkBuddy 原始本地分支可供逐字比对。
- 当前建议保留功能分支。真实提供方还没有在本次小额上限内走完全过程，暂不建议直接合并 main。
