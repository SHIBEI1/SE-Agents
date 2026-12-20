# H3 后的规格冻结与设计交付

本次基于分支 `薛道民-optimize-deliberation-v2`、HEAD `a98d239` 和工作区已有的追溯改造。对照实验使用修改前的实际工作区。未调整 H1、H2、H3 的选项、授权或候选讨论机制。

## 工作流变化

原流程在生成规格后调用局部修正和冻结校验。即使只有一条多出的 Could 需求，校验也会终止本次运行。报告和设计遇到同类问题时也可能停止。

新流程把 H3 范围、待校验草稿和已批准文档分开。图中只增加一个程序节点。修复在节点内按有限次数执行。

```text
H3 → 保存 ScopeBaseline → 原有签署及方案确认
   → requirements_spec → 保存 pending_draft
   → scope_validate → 局部修复、复验、保存需求追踪
   → requirements_confirm → technical_report
   → engineering_design → design_confirm
   → task_decompose → plan_review → 原计划确认和编排
```

- 需求确认与设计确认保留原有的自动确认和人工复核策略。新流程没有新增范围确认。仅剩一般条件时允许继续设计。关键事实、未满足的硬约束和 P0 异议仍需按原机制处理。确认假设不产生证据。
- `scope_status` 从冻结标志和基线派生。规格状态依次为 DRAFT、VALIDATING、FROZEN 或 FROZEN_WITH_NOTES。未解决的核心缺口进入 BLOCKED。下游报告或设计失败会标明具体产物，保留已通过的上游规格。
- `Store.run` 增加 execution_status，保留旧 status 和 outcome。等待确认时为 WAITING_HUMAN，预算暂停为 PAUSED，终止性校验失败为 FAILED。历史 API 的 partial 仍可能表示不同原因，可结合 pause、issues 和 spec_status 区分。未知程序异常沿原失败路径记录并抛出。

## 范围和审批

`FunnelState.baseline` 是冻结的 Pydantic 对象。三个功能集合都使用不可变的 (F-ID, 功能名) 对，引用现有注册表，保留改名和退役编号。

| 字段 | 来源 |
| --- | --- |
| baseline_id、scope_hash | 固定前缀和哈希短码、完整 SHA-256 |
| version | 已冻结快照的次数，批准重开后递增 |
| frozen_option、frozen_version | H3 或正式重开时的方案和版本 |
| required_features | 程序生成的 V1 需求骨架 |
| excluded_features、deferred_features | 禁止交付和后续规划 |
| decision_refs | 漏斗决策快照的引用，排除后续假设复核记录 |

哈希使用项目的 canonical JSON 和 digest，输入包括版本、方向、三组功能和快照决策引用。时间、警告、重试计数、运行状态不参与。节点读取和提交时检查快照、注册表与基线，普通节点不得替换哈希。批准重开后清空现行规格、报告、设计、计划、追踪和审批，保留历史版本。旧缓存按新哈希隔离。历史冻结记录在快照和决策校验通过后补建基线，旧文档通过原内容摘要兼容，保留已有审批指纹。只有自由文本的旧选择仍需原流程确认范围。

需求和设计审批沿用文档 fingerprint。范围哈希属于文档内容，运行备注保存在漏斗状态外层。正文、验收、约束或决策发生变化仍须重走原审批。范围哈希只用于一致性检查，无法抵御直接同时篡改数据库内所有关联记录。

## 校验与修复

| 问题 | 行为 |
| --- | --- |
| 越界、错误优先级、错误编号 | 以 H3 表重建条目顺序，精确名称可重新关联编号。清理非法引用和独立的越界内容，复验模块、接口、实体、流程、任务依赖 |
| 普通假设或验证缺口 | 保留 assumptions、verification_gaps、verification_conditions 或检查记录。已隔离的建议不进入任务 |
| 缺失验收、缺少模块、章节清理后不足 | 按缺口批量请求补丁，优先复用已签署条目。不得用占位内容通过校验 |
| 明确依赖排除项且无替代、范围或核心约束仍冲突 | 保留草稿、问题和阻断原因，停止正式交付 |

规格上下文分为首版表、实现依据和风险。已有讨论中的设计决策与证据继续保留。模型可以细化技术规则、接口、数据、异常处理和验收。技术报告需求表与已批规格同步。测试缺项只从已批准且可完整解析的 Given / When / Then 复制。任务剔除后重查引用及开发与测试覆盖。执行前再次核对审批、追踪和文档绑定。

默认 `max_scope_repairs=2`，可配 0–3。0 关闭自动范围修正。程序清理按产物单次遍历，只有局部模型调用按运行及基线共享限额。每次补丁预估总量默认最多 8192 Token，输出最多 2048 Token，同时受阶段、全局调用、Token 和时间预算限制。无进展即停。原有模型格式错误重试和计划评审轮数另有上限。

缓存键包含阶段、角色、输入指纹及含 JSON Schema 的提示词指纹。范围哈希、目标 F-ID 或章节进入输入。恢复时沿 SQLite 检查点继续，已经成功的补丁按相同输入复用。预算耗尽不会自动扩容，恢复时指定新累计额度。上游模型响应仍须先形成可解析的结构，无法恢复未完整返回的流式片段。

## 离线对照

使用测试夹具 `test_funnel_contract.start / to_scope / answer`，想法为“查找校园开放自习空间，减少白跑”。污染组在 requirements_spec 中追加 R99、Could、自动预约、保存预约记录。终点为 plan_confirm，任务尚未获批、执行或验收。

| 版本和输入 | 调用 | 模拟 Token | 整份规格重生成 | 范围修正 | 最终冻结失败 | 到达任务确认 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 修改前正常 | 35 | 55,075 | 0 | 0 | 0 | 是 |
| 修改后正常 | 35 | 53,215 | 0 | 0 | 0 | 是 |
| 修改前污染 | 24 | 36,930 | 0 | 0 | 1 | 否 |
| 修改后污染 | 35 | 53,240 | 0 | 1 次程序修正 | 0 | 是 |

两个固定输入的设计交付从 1/2 变为 2/2。污染组多出的 11 次调用用于原先没有执行的报告、设计和计划阶段。正常路径模拟 Token 降低约 3.4%。另用同一基线的两个功能、相同 Patch 契约与 ModelRunner 比较补全，合批 1 次为 675 Token，分开 2 次为 1,252 Token。模拟值按项目字符估算，不能推算实际账单或线上成功率。

## 实现入口

- `integration/schemas.py`、`integration/planning.py` 维护基线、问题、状态、配置和文档绑定。
- `assignment-1/assignment1/funnel.py` 的 make_baseline、guard、scoped_input、normalize_rows 与 local_repair 管理冻结边界。scope_contract.py、traceability.py 负责范围与交付复验。
- `assignment-1/assignment1/scope_repair.py` 实现局部补全、报告章节修正和计划清理。`assignment-3/assignment3/technical.py` 在章节传给下游前校验。
- `integration/workflow.py` 管理路由与审批。`models.py`、`budgets.py`、`prompts.py`、`mock.py` 管理补丁成本、契约和离线应答。`storage.py`、`service.py`、`presentation.py`、`reporting.py` 负责状态、恢复和展示。
- `tests/test_scope_delivery.py`、`tests/test_funnel_contract.py` 覆盖正常、污染、补丁、阻断、重开、条件性规格和恢复。用项目 Python 3.11 开发环境执行 `python -m pytest -q`。

## 边界

文本识别依赖功能名、登记别名、有限同义表达和句内否定规则。跨句隐含依赖、完全改写的新能力、SQL 或代码中的语义需要额外验证。建议后续用真实失败样本扩充回归，优先评估误删和漏检，再决定是否需要更强的语义检查。报告质量、验收可观察性和实现可行性仍需真实项目验证。


## 本次验证记录

- P0 定向回归共 8 项通过。P1 验证暂停和重启、局部恢复、无进展退出，并修复旧草稿恢复入口及工作台异步测试时序。
- 项目 tests 与 assignment-2/tests 分六组运行，分别通过 23、56、44、80、90、66 项，合计 359 项通过、1 项跳过。Windows 当前用户缺少创建符号链接的权限。
- 随后补充基线替换和非关键条件流转测试并调整报告与状态处理。复跑相关测试，漏斗、条件确认、追溯和技术报告两组分别通过 18 和 17 项。最后修正条件分支的一处缺失导入，重新运行新测试文件与目录冲突测试，9 项通过、1 项跳过。各次运行存在重叠，不累加到全量结果。
- Ruff 与 git diff --check 通过。使用 Python 3.11 和本机已有依赖，显式指定源码与依赖目录，避免本机虚拟环境启动时按 GBK 读取带中文路径的 .pth 文件。未改动本机虚拟环境，未使用付费 API。
