# 公共文档

本目录存放小组共用的文档。

- [人工引导式倒三角收敛](human-funnel.md) 介绍三轮决策、冻结、受控变更与校园示例。
- [需求—设计—任务—测试验收矩阵](acceptance-matrix.md) 说明按需求汇总验收状态、证据与缺口的规则和展示位置。
- [design-v2.md](design-v2.md)：v2.0 设计报告（黑板驱动的多智能体创意论证方案）。

## 作业与代码对应

| 目录 | 作业 | 职责 | 主要代码 |
| --- | --- | --- | --- |
| `assignment-1/` | 作业一 · 需求生成 | 想法 → 多体讨论 → 建设方案 → 多方评价 → 需求规格 | `assignment-1/assignment1/{deliberation,chat}.py` |
| `assignment-2/` | 作业二 · 需求解析 | 设计规格 → 任务分解 → 编排器（独立原型） | `assignment-2/src/orchestrator/*` |
| `assignment-3/` | 作业三 · 项目实现 | 确认方案 → 生成项目代码与验收 | `assignment-3/assignment3/{project,acceptance,technical}.py` |
| `integration/` | 整体整合 | LangGraph 工作流、服务、界面、共享模块 | `integration/*` |

### 关键说明

- `assignment-2/` 是独立、自成一体的作业二原型（CLI + SQLite，自带 `vendor/pyyaml` 与示例规格），与其余目录没有 import 关系；它由原先的 `homework2/` 改名而来。
- `integration/` 里仍保留 `planning.py`、`task_execution.py`、`engineering_ui.py`——它们是**完整流程内嵌的任务分解引擎**（即旧版作业二），供 `workflow.py` 串起「需求规格 → 设计规格 → 任务 → 执行看板」的全链路；优化后的独立作业二在 `assignment-2/`。
- 共享模块 `models.py`、`storage.py`、`schemas.py`、`prompts.py`、`mock.py`、`reporting.py`、`presentation.py`、`human.py`、`windows_io.py` 位于 `integration/`，被 `assignment-1` 和 `assignment-3` 依赖。

### 依赖方向

```text
assignment-1 (需求生成) ──┐
assignment-3 (项目实现) ──┼──> integration (共享模块 + 工作流编排)
                          │
         integration 的部分模块 ──> assignment-3 (task_execution 复用 check_path)
```

包之间的导入均为单向，无循环依赖。
