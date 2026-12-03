# 整体整合

把 `assignment-1`（需求生成）、`assignment-3`（项目实现）串成一条完整工作流，并承载所有共享模块。

## 负责范围

- LangGraph 工作流编排：`workflow.py`
- 应用服务与任务调度：`service.py`
- 网页入口：`app.py`（Streamlit）
- 命令行入口：`cli.py`
- 完整流程内嵌的任务分解引擎（旧版作业二）：`planning.py`、`task_execution.py`、`engineering_ui.py`
- 共享模块：`models.py`、`storage.py`、`schemas.py`、`prompts.py`、`mock.py`、`reporting.py`、`presentation.py`、`human.py`、`windows_io.py`

## 依赖方向

`integration` 依赖 `assignment1` 与 `assignment3` 的包；`assignment-2/` 为独立原型，与 `integration` 无 import 关系。

## 运行

```powershell
# 网页
.\.venv\Scripts\python.exe -m streamlit run integration/app.py --server.address 127.0.0.1 --server.port 8501

# 命令行
.\.venv\Scripts\se-agents.exe start examples/campus-study.md --workflow full
.\.venv\Scripts\se-agents.exe start examples/design-notes.md --workflow planning --max-parallel 2
```

## 验证

```bash
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check integration assignment-1 assignment-3 tests conftest.py
```
