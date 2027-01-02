# SE-Agents 系统总体架构

SE-Agents 不是一个“输入提示词直接吐代码”的单体对话工具，而是一套面向软件工程全生命周期的**多智能体协同技术设计工作台**。系统以**强类型共享黑板**为唯一业务事实来源、以 **LangGraph 显式状态机**驱动跨阶段协作与人工门禁、以**只读全流程可观测与隔离冷启动验收**守住工程交付底线。

![SE-Agents System Architecture Panorama](./assets/architecture-panorama.png)

---

## 1. 为什么需要这套架构

直接让单个大模型把一句模糊需求扩写成设计与代码，在真实软件工程中普遍暴露三类结构性痛点：

1. **需求漂移与越界加戏**：模型倾向于把自身推断伪装成用户硬要求，或在设计、编码阶段悄悄塞入用户已明确排除的功能（如 SSO、支付、短信推送）。
2. **单视角盲区与假通过**：缺少独立对抗审校与跨文件约束校验，极易出现“单文件语法通过但跨层接口错配”“逻辑单测全绿但前端页面交互断裂”的伪验收。
3. **过程黑盒与不可控成本**：多智能体自由讨论既容易陷入无限拉锯或互相附和，又难以追查哪次调用最贵、哪个版本改偏了需求、以及失败究竟卡在哪条依赖链。

SE-Agents 的核心设计哲学可以浓缩为一句话：**程序设底线，模型写业务；人拍高杠杆决策，系统留可核查证据。**

---

## 2. 系统地图：三大横切底座 × 三大生产阶段

### 横切底座（Foundation）

| 底座模块 | 核心职责 | 主要代码落点 |
| --- | --- | --- |
| **LangGraph 状态机与检查点** | 显式管理并行发散、屏障汇合、条件循环与人工中断门禁；基于 `langgraph-checkpoint-sqlite` 实现任意节点断点续跑与已校验阶段复用 | `integration/workflow.py` · `integration/service.py` |
| **Pydantic v2 共享黑板与 SQLite** | 唯一业务事实来源：草案、异议、五维评分、签署、决策与追溯矩阵全部经 Pydantic v2 强校验并绑定版本号与内容指纹后落库，讨论记录仅作审计 | `integration/schemas.py` · `integration/storage.py` |
| **ModelRunner 预算与安全网关** | 统一封装 DeepSeek 与 OpenAI-Compatible 模型调用；提供事务级预算预留、子步输入/提示词哈希缓存、按任务路由、退避重试与 `secret_guard` 密钥脱敏 | `integration/models.py` · `integration/budgets.py` · `integration/context_budget.py` · `integration/secret_guard.py` |

### 三大生产阶段（Production Phases）

| 生产阶段 | 输入 → 输出 | 核心机制 | 深入阅读 |
| --- | --- | --- | --- |
| **Part-1 · 需求论证与设计契约** | 自然语言想法 → 带内容指纹的 `Design Spec v0.1` | 四角色隔离发散、探索维度矩阵、P0–P3 异议分级与内部裁决、H1/H2/H3 倒三角收敛、SHA-256 `scope_hash` 范围冻结、三档复杂度自动分流 | [`part-1-convergence.md`](./part-1-convergence.md) |
| **Part-2 · 任务编排与双测复验** | `Design Spec v0.1` → `Orchestration Handoff v0.1` | PM Agent 拆解/审核/修订三角色闭环、DAG 无环与 Must 需求双覆盖硬校验、关键路径甘特排期、独立看板隔离试跑与单测+浏览器双验 | [`part-2-orchestration.md`](./part-2-orchestration.md) |
| **Part-3 · 全流程可观测与隔离构建** | 全链路 SQLite 证据 & 已确认计划 → `WorkflowTraceBundle` & 可运行项目 | Live Graph 五视图只读投影、五步 Span 精准归因、跨版本领域 Diff、七步硬门槛分层构建、隔离冷启动验收与五条刚性修复刹车 | [`part-3-observability-build.md`](./part-3-observability-build.md) |

---

## 3. 跨阶段双路径契约（Dual Data Paths）

三个核心模块既可由 Streamlit 统一工作台串联为完整流水线，也可按「仅 Part-1」「导入 Part-2」独立运行。将各模块粘合起来的是**两条严格解耦的数据路径**：

```mermaid
flowchart LR
    U[一句自然语言想法 / 已有规格] --> P1[Part-1 · 需求论证与设计契约]
    P1 -->|"业务契约 1: Design Spec v0.1 (JSON/MD)"| P2[Part-2 · 任务编排与执行看板]
    P2 -->|"业务契约 2: Orchestration Handoff v0.1 (ZIP)"| P3B[Part-3 · 七步硬门槛构建与冷启动验收]

    P1 -.->|"事件 / 用量 / 黑板快照"| DB[(SQLite · workshop.sqlite)]
    P2 -.->|"任务卡 / 依赖 / 签收"| DB
    P3B -.->|"文件生成 / 修复 / 验收日志"| DB

    DB -->|"只读过程观测路径"| P3O[Part-3 · Live Graph 可观测面板]
    P3O --> TRACE[脱敏导出 · WorkflowTraceBundle v1.0]
```

1. **业务交接路径（契约驱动）**：
   - **Part-1 → Part-2**：通过 `integration/spec_adapter.py` 将内部 `DesignSpecification` 转为标准 `Design Spec v0.1`（JSON Schema 校验），附带冻结需求 ID、验收条件、模块接口与 `decision_context`；Part-2 独立原型与主工作台均可直接消费。
   - **Part-2 → Part-3**：确认计划与执行产物导出为标准交接包 `Orchestration Handoff v0.1`（含 `manifest.json`、产物 SHA-256 摘要、人工验收记录与 `ready_for_acceptance` 判定），可通过 `se-agents inspect-handoff` 离线核验。
2. **过程观测路径（只读无损）**：
   - 工作流、模型层、任务执行与构建模块统一向 `workshop.sqlite` 写入活动（`activities`）、调用（`calls`）与不可变黑板快照（`revisions`）。
   - Part-3 可观测模块全程采用**只读投影**（CLI 导出通过 SQLite backup 创建只读副本），翻查历史版本、对比 Diff 或导出复盘包绝不触发任何模型调用或状态变更。

---

## 4. 四条系统级不变量（System-Wide Invariants）

以下四条约束直接编码在状态机与校验程序中，**不依赖大模型的自觉性**：

1. **黑板即唯一事实源（Blackboard Over Chat）**：模型输出只是未经确认的候选提案，必须通过 Pydantic Schema、引用完整性和内容指纹校验后才允许提交黑板；下游角色读取的是结构化黑板投影而非自由聊天记录。
2. **严禁作者自审与伪造人工签收（No Self-Review, No Forged Approval）**：异议按专业领域交叉路由，强制独立复核；所有人工确认节点绑定当前文档内容指纹（`snapshot`），退回修改后旧指纹自动失效；主持人、编排器与执行 Agent 均不可代替人工签收。
3. **范围单调收敛与指纹守门（Monotonic Scope Contraction）**：首版需求经 H3 冻结后即计算不可变 SHA-256 `scope_hash`，后续技术报告、设计规格与任务编排阶段一旦夹带已排除项，立即被 `scope_contract` 拦截或触发有上限的局部清理。
4. **诚实验收与刚性止损（Honest Verification & Hard Brakes）**：测试实际运行数为 0 时，即便进程退出码为 0 也直接判失败；自动修复触发连续无进展、空改/补丁重叠、源码哈希震荡、末轮退步或删测作弊五条红线之一即刻刹车，保留最优版本并如实暴露失败报文。

---

## 5. 人机权责边界

| 决策类别 | 责任主体 | 机制保障 |
| --- | --- | --- |
| 产品方向筛选（H1）、唯一方案拍板（H2）、首版范围取舍（H3） | **人类用户** | LangGraph 显式暂停门禁，提交结构化 `request_id`、`value` 与 `reason` 并落盘 `decisions` 表 |
| 需求/设计规格确认、任务计划批准、关键待验证条件书面确认、最终交付签收 | **人类用户** | 确认按钮绑定内容指纹；`actor` 非 `human`/`demo` 的关键确认请求会被校验层拒绝 |
| 约束筛查、P1 普通分歧裁决、DAG 无环与覆盖率检查、预算预留、冷启动实测与五条修复刹车 | **确定性程序** | 独立于 LLM 的 Python 规则引擎执行，100% 可复现、全量纳入自动化回归测试 |
| 候选构思、跨视角批判、规格起草、任务拆解、代码/测试编写与定向补丁 | **多角色 LLM** | 受限于 Pydantic 结构化输出、角色视野隔离、白名单修复路径与预算上限 |

---

## 6. 工作台入口实景

![SE-Agents Workbench Overview](./assets/workbench-overview.png)

工作台前端（`integration/app.py`）在同一界面内统一承载三种入口：**完整流程**、**仅 Part-1（产出设计规格）** 与 **Part-2（导入 Design Spec 拆解编排）**，并内置累计 Token 与估算费用双上限设置及免 API Key 的 v14 完整示例回放。
