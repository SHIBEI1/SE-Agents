# 作业一 · 需求生成

把一句话软件想法，经多智能体讨论收敛为可确认的**需求规格**。

## 技术栈与运行入口

作业一遵循[团队技术规范](../docs/technical-standards.md)，复用仓库根目录的 [`pyproject.toml`](../pyproject.toml) 和 [`uv.lock`](../uv.lock)。具体依赖版本由锁文件统一确定。

| 技术 | 作业一中的用途 |
| --- | --- |
| Python 3.11.x、uv | 运行和管理根项目的统一环境 |
| LangGraph 1.x、SQLite | 编排发散、协商、收束和人工确认。通过 LangGraph 的 SQLite 检查点恢复运行，业务记录由 `integration/storage.py` 持久化 |
| OpenAI Python SDK 2.x | 由 `integration/models.py` 的 `ModelRunner` 统一发起模型调用，使用根目录 `.env` 或进程环境中的模型配置 |
| Pydantic 2.x、JSON | 校验模型输出、共享黑板和需求规格。向作业二交付结构化 `DesignSpecification` |
| Streamlit 1.x | 通过 `integration/app.py` 展示多角色论证并处理人工确认 |
| pytest 8.x–9.x、Ruff 0.x | 使用根项目的 `dev` 依赖组进行回归和静态检查 |

从仓库根目录安装依赖并选择网页或命令行入口。

```bash
uv sync --locked
uv run --locked streamlit run integration/app.py --server.address 127.0.0.1 --server.port 8501
uv run --locked se-agents start examples/campus-study.md --workflow full
```

在网页左侧「更多设置」中选择「完整流程：从想法到任务编排」。真实模型的配置方式见[项目使用说明](../使用说明.md)。

## 负责范围

想法 → 框定 → 四角色独立发散 → 聚类 → 跨角色批判 → 分歧处理 → 评分 → 选方向 → 起草 Proposal → 签署 → 需求规格。

## 代码

- `assignment1/deliberation.py`：聚类、批判校验、分歧、评分、共识、签署、Proposal 组装等规则。
- `assignment1/chat.py`：从用户原话摘录框定信息（目标用户 / 目标 / 约束）。

## 依赖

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
