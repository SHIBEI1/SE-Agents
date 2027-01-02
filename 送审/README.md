# SE-Agents 送审材料导读

本目录集中存放 **SE-Agents（多智能体协同软件工程技术设计工作台）** 的预答辩汇报 PPT（备注栏已内嵌逐页讲稿）、1080p 产品演示视频、平台核心工程笔记与快速导航索引，便于一站式查阅与答辩交付。

---

## 1. 预答辩汇报 PPT 与产品演示视频

| 材料 | 说明 | 路径 |
| --- | --- | --- |
| **项目整体汇报 PPT** | 共 13 页，完整覆盖总体架构、Part-1 / Part-2 / Part-3 核心机制、校园社团 v14 实战演示、定量验证与诚实复盘（备注栏已内嵌完整逐页讲稿） | [`SE-Agents_项目整体汇报.pptx`](./SE-Agents_项目整体汇报.pptx) |
| **工作台全流程演示视频（04:07）** | 1080p 30fps，内嵌中文字幕；完整演示需求输入、三轮倒三角决策、多角色交叉评审、设计规格下载与导入、甘特排期、Live Graph 观测回放、构建产物与历史验收 | [`01_SE-Agents_工作台流程演示.mp4`](./01_SE-Agents_工作台流程演示.mp4) |
| **校园社团 v14 实操视频（00:55）** | 1080p 30fps，内嵌中文字幕；基于 v14 独立副本与全新数据库实跑负责人创建发布、学生报名（返回 201）与刷新确认、名单筛选打印及管理员只读汇总 | [`02_校园社团项目演示.mp4`](./02_校园社团项目演示.mp4) |

### 视频章节时间轴

- **主片 `01_SE-Agents_工作台流程演示.mp4`（04:07）**：`00:00` 需求输入与模型设置 → `00:25` 历史会话与三轮决策 → `01:00` 多角色论证与交叉评审 → `01:28` 需求追踪与技术设计 → `01:55` 导入设计规格 → `02:05` 排期与任务依赖 → `02:40` 运行观测与版本回放 → `03:20` 构建产物与历史验收 → `03:54` 自动修复与交付
- **副片 `02_校园社团项目演示.mp4`（00:55）**：`00:00` 负责人创建与发布 → `00:17` 学生报名与刷新确认 → `00:29` 名单筛选与打印 → `00:45` 管理员核对汇总

---

## 2. 代表性端到端交付案例（已内置于仓库）

新克隆仓库并启动工作台后，无需配置 API Key 即可在左侧「历史任务」中直接回放内置演示会话；完整源码、已确认设计方案、前端规范、接口契约与构建验收记录均位于 [`../integration/demo_data/campus-club-v14/`](../integration/demo_data/campus-club-v14/)：

- **《校园社团活动管理平台（v14）》（全链路贯穿案例）**
  - **简介**：从一句自然语言想法出发，经历 Part-1 四角色发散、H1/H2/H3 三轮人工引导式倒三角收敛与 SHA-256 范围冻结、Part-2 PM Agent 任务拆解（10 项任务 / 41 小时关键路径排期），最终通过 Part-3 自动生成基于 Python 3.11 标准库与 SQLite 的多角色 Web 应用（含社团负责人、学生、只读管理员三类角色与浏览器打印名单）。
  - **案例产物**：
    - 完整交付目录：[`../integration/demo_data/campus-club-v14/`](../integration/demo_data/campus-club-v14/)
    - 应用运行说明：[`../integration/demo_data/campus-club-v14/README.md`](../integration/demo_data/campus-club-v14/README.md)
    - 已确认技术方案：[`../integration/demo_data/campus-club-v14/docs/approved-design.md`](../integration/demo_data/campus-club-v14/docs/approved-design.md)
    - 前端设计规范：[`../integration/demo_data/campus-club-v14/docs/DESIGN.md`](../integration/demo_data/campus-club-v14/docs/DESIGN.md)
    - 项目契约 JSON：[`../integration/demo_data/campus-club-v14/docs/project-contract.json`](../integration/demo_data/campus-club-v14/docs/project-contract.json)
    - 构建与验收记录：[`../integration/demo_data/campus-club-v14/docs/build-checks.md`](../integration/demo_data/campus-club-v14/docs/build-checks.md)

---

## 3. 平台核心工程笔记（本目录自包含，配架构图与实景图）

- **工程笔记总导航**：[`./工程笔记/README.md`](./工程笔记/README.md)
- **系统总体架构与不变量（含架构全景图）**：[`./工程笔记/architecture/architecture.md`](./工程笔记/architecture/architecture.md)
- **三大生产阶段深度细则**：
  - [Part-1 · 需求论证、倒三角收敛与设计契约](./工程笔记/architecture/part-1-convergence.md)
  - [Part-2 · 任务编排、关键路径排期与双测复验](./工程笔记/architecture/part-2-orchestration.md)
  - [Part-3 · 全流程可观测框架、七步硬门槛构建与冷启动验收](./工程笔记/architecture/part-3-observability-build.md)
- **工程规程与红线清单**：[`./工程笔记/engineering-practices.md`](./工程笔记/engineering-practices.md)
- **量化验证、演进实录与已知边界**：[`./工程笔记/verification-and-evolution.md`](./工程笔记/verification-and-evolution.md)

---

## 4. 仓库扩展工程文档与规范

- **公共文档总览与三档评测基线**：[`../docs/README.md`](../docs/README.md)
- **人工引导式倒三角收敛机制与实证**：[`../docs/human-funnel.md`](../docs/human-funnel.md) · [`../docs/human-funnel-campus.md`](../docs/human-funnel-campus.md) · [`../docs/human-funnel-validation.md`](../docs/human-funnel-validation.md)
- **跨模块接口契约 v1.0（Part-1 → Part-2 → Part-3）**：[`../assignment-2/docs/接口契约-Part1到Part3-v1.0.md`](../assignment-2/docs/接口契约-Part1到Part3-v1.0.md)
- **全流程可观测框架设计与原型实现**：[`../docs/observability-framework.md`](../docs/observability-framework.md)
- **需求—设计—任务—测试验收矩阵与追溯样例**：[`../docs/acceptance-matrix.md`](../docs/acceptance-matrix.md) · [`../docs/trace-example/`](../docs/trace-example/)
- **团队技术规范与 v2.0 总体设计报告**：[`../docs/technical-standards.md`](../docs/technical-standards.md) · [`../docs/design-v2.md`](../docs/design-v2.md)
- **三大核心模块说明**：[Part-1](../assignment-1/README.md) · [Part-2](../assignment-2/README.md) · [Part-3](../assignment-3/README.md)
