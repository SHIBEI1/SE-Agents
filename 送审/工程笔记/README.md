# SE-Agents · 平台核心工程笔记

本目录汇总 **SE-Agents（多智能体协同软件工程技术设计工作台）** 的系统总体架构、三大核心阶段机制细则、工程红线与量化验证复盘。所有内容均以仓库 **`main` 主干**（HEAD `647c7f1`，108 次提交）的真实源码、实测数据与内置 **《校园社团活动管理平台（v14）》** 端到端交付产物为唯一事实口径。

> 本目录采用模块化树状结构组织，配齐架构全景图与真实运行实景图；各篇自包含且可离线独立阅读，既可在仓库中查阅，也可直接作为答辩辅助材料整体交付。

---

## 基线口径一览（`main` 分支实测）

| 维度 | 实测口径 |
| --- | --- |
| **仓库与基线** | `https://github.com/SHIBEI1/SE-Agents` · 默认分支 `main`（`647c7f1`，108 commits） |
| **核心平台规模** | 89 个核心 Python 模块 / 33,133 行核心代码（Part-1 22 模块 7,203 行 · Part-2 22 模块 3,423 行 · Part-3 16 模块 6,899 行 · 集成层 29 模块 15,608 行） |
| **自动化回归** | 52 个测试文件 / **529 个自动化测试用例**；全仓 `ruff check`（含 `C901 ≤ 15` 圈复杂度门禁）通过 |
| **三套核心契约** | `Design Spec v0.1`（Part-1 → Part-2） · `Orchestration Handoff v0.1`（Part-2 → Part-3） · `WorkflowTraceBundle v1.0`（全链路只读追溯） |
| **端到端贯穿案例** | 《校园社团活动管理平台（v14）》（Python 3.11 标准库 + SQLite，零外部依赖多角色本地 Web 应用） |

---

## 目录与阅读路线

### 1. 系统架构与三大生产阶段

| 文档 | 核心内容 | 入口 |
| --- | --- | --- |
| **系统总体架构** | 五层协同全景图、三大横切底座（黑板 / LangGraph / ModelRunner）、跨阶段契约交接、四条系统级不变量与人机权责边界 | [`architecture/architecture.md`](./architecture/architecture.md) |
| **Part-1 · 需求论证与设计契约** | 四角色隔离发散、探索维度矩阵、P0–P3 异议分级与内部裁决、H1/H2/H3 人工引导式倒三角收敛、SHA-256 `scope_hash` 范围冻结、三档复杂度分流 | [`architecture/part-1-convergence.md`](./architecture/part-1-convergence.md) |
| **Part-2 · 任务编排与双测复验** | `Design Spec v0.1` 契约适配、PM Agent 拆解/审核/修订三角色闭环、DAG 无环与 Must 双覆盖硬门禁、关键路径甘特图、独立看板与单测+浏览器双验 | [`architecture/part-2-orchestration.md`](./architecture/part-2-orchestration.md) |
| **Part-3 · 全流程可观测与隔离构建** | 三层互补证据、Live Graph 五步 Span 精准归因、跨版本领域 Diff 与脱敏导出、七步硬门槛分层构建、隔离冷启动验收与五条刚性刹车 | [`architecture/part-3-observability-build.md`](./architecture/part-3-observability-build.md) |

### 2. 工程规程、量化验证与诚实复盘

| 文档 | 核心内容 | 入口 |
| --- | --- | --- |
| **工程规程与红线清单** | 跨模块接口约定、预算预留与停止保护、Ruff 复杂度门禁、AI 辅助开发红线（`Never` 禁令）、CLI 操作与复现手册 | [`engineering-practices.md`](./engineering-practices.md) |
| **量化验证、演进实录与已知边界** | 收敛对照基准、三档复杂度分流实测、v14 全链路端到端实证、关键工程问题根治记录、诚实边界与 v0.2 演进路线 | [`verification-and-evolution.md`](./verification-and-evolution.md) |

---

## 关联材料

- **预答辩汇报 PPT（13 页，备注栏内嵌逐页讲稿）**：[`../SE-Agents_项目整体汇报.pptx`](../SE-Agents_项目整体汇报.pptx)
- **送审目录导读**：[`../README.md`](../README.md)
- **端到端 v14 案例完整产物**：[`../../integration/demo_data/campus-club-v14/`](../../integration/demo_data/campus-club-v14/)
- **跨模块接口契约 v1.0 规范全文**：[`../../assignment-2/docs/接口契约-Part1到Part3-v1.0.md`](../../assignment-2/docs/接口契约-Part1到Part3-v1.0.md)
