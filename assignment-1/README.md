# 作业一 · 需求生成

把一句话软件想法，经多智能体讨论收敛为可确认的**需求规格**。

## 负责范围

想法 → 框定 → 四角色独立发散 → 聚类 → 跨角色批判 → 分歧处理 → 评分 → 选方向 → 起草 Proposal → 签署 → 需求规格。

## 代码

- `assignment1/deliberation.py`：聚类、批判校验、分歧、评分、共识、签署、Proposal 组装等规则。
- `assignment1/chat.py`：从用户原话摘录框定信息（目标用户 / 目标 / 约束）。

## 依赖

- 依赖 `integration/` 中的共享模块（`schemas.py` 数据结构、`models.py` 模型调用、`presentation.py` 展示、`human.py` 人工校验）。
- 由 `integration/workflow.py` 的 LangGraph 节点（`frame`、`diverge_*`、`cluster`、`critique`、`resolve`、`score`、`select`、`draft`、`signoff`）编排调用。

## 验证

```bash
.\.venv\Scripts\python.exe -m pytest -q
```
