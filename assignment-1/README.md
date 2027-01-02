# Part-1 · 多智能体论证与设计规格

从软件想法出发，通过多体讨论形成建设方案，经多方评价和需求规格确认，交付Part-2可导入的**设计规格**。

## 技术栈与运行入口

Part-1遵循[团队技术规范](../docs/technical-standards.md)，复用仓库根目录的 [`pyproject.toml`](../pyproject.toml) 和 [`uv.lock`](../uv.lock)。具体依赖版本由锁文件统一确定。

| 技术 | Part-1中的用途 |
| --- | --- |
| Python 3.11.x、uv | 运行和管理根项目的统一环境 |
| LangGraph 1.x、SQLite | 编排发散、协商、收束和人工确认。通过 LangGraph 的 SQLite 检查点恢复运行，业务记录由 `integration/storage.py` 持久化 |
| OpenAI Python SDK 2.x | 由 `integration/models.py` 的 `ModelRunner` 统一发起模型调用，使用根目录 `.env` 或进程环境中的模型配置 |
| Pydantic 2.x、JSON | 校验模型输出、共享黑板和需求规格。向Part-2交付结构化 `DesignSpecification` |
| Streamlit 1.x | 通过 `integration/app.py` 展示多角色论证并处理人工确认 |
| pytest 8.x–9.x、Ruff 0.x | 使用根项目的 `dev` 依赖组进行回归和静态检查 |

从仓库根目录安装依赖并选择网页或命令行入口。

```bash
uv sync --locked
uv run --locked streamlit run integration/app.py --server.address 127.0.0.1 --server.port 8501
uv run --locked se-agents start idea.md --workflow full
```

在工作台点击「新建任务」并发送想法即可进入完整流程。真实模型的配置方式见[项目使用说明](../使用说明.md)。

## 负责范围

想法 → 自主补全需求 → 四角色独立发散 → 约束筛查与候选比较 → 定向协商 → 冻结推荐版本 → 内部裁决 → 签署前预检 → 四角色可执行性审查 → 确认产品方向 → 确认需求规格 → 生成并确认设计规格。

普通产品和技术取舍由系统处理。用户明确要求、推断和待验证假设有各自的来源记录。正式审查允许保留意见，硬性缺陷须修复或经独立复核排除。条件性规格保留待验证事项，并暂停进入实施设计。

实现、兼容性说明与对照实验见[任务一收敛机制改造报告](../docs/assignment1-convergence.md)。

## 独立交付与观测

1. 在工作台选择「仅 Part-1（产出设计规格）」。在「观点与异议」按候选查看辩论、版本演化与异议处理，在「权衡与决策」比较多维评分和最大分歧。
2. 确认设计后流程在 `design_confirm` 结束。下载 `design-spec.json` 或附标准数据区块的 `design-spec.md`。内部模型经 [spec_adapter.py](../integration/spec_adapter.py) 转为 [Design Spec v0.1](../assignment-2/docs/接口契约-Part1到Part3-v1.0.md)。
3. 新建任务并选择[Part-2](../assignment-2/README.md)入口，导入已确认规格，由 PM Agent 拆解任务并编排。要连续完成两个阶段，可从一开始选择「完整流程」。
4. [Part-3的可观测面板](../docs/observability-framework.md)可在论证期间查看阶段、模型调用、人工决策和版本差异。

## 代码

- `assignment1/deliberation.py`：聚类、批判校验、分歧、评分、共识、签署、Proposal 组装等规则。
- `assignment1/chat.py`：从用户原话摘录框定信息（目标用户 / 目标 / 约束）。

## 依赖

- `assignment1/decision_policy.py`、`assignment1/convergence.py`：异议分级、授权、内部裁决、预检和版本审查。
- 依赖 `integration/` 中的共享模块（`schemas.py` 数据结构、`models.py` 模型调用、`presentation.py` 展示、`human.py` 人工校验）。
- 由 `integration/workflow.py` 的 LangGraph 节点（`frame`、`diverge_*`、`cluster`、`critique`、`resolve`、`score`、`select`、`draft`、`signoff`）编排调用。

## 回放与验证

从项目根目录运行。每次回放使用新的输出目录。

```bash
uv run --locked python -m assignment1.benchmark --provider mock --output data/benchmark-mock
uv run --locked python -m assignment1.benchmark --provider configured --env-file .env --output data/benchmark-real
```

```bash
uv run --locked pytest -q
uv run --locked ruff check assignment-1/assignment1 integration tests conftest.py
```
