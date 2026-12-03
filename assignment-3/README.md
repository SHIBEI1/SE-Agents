# 作业三 · 项目实现

把已确认的技术方案落成可运行的**项目代码与验收**。

## 负责范围

确认方案 → 技术报告 → 生成源码/配置/测试/README → 写入目录 → 本机验收（可选）。

## 代码

- `assignment3/project.py`：项目规划、文件生成、写入目录、冲突与路径安全校验。
- `assignment3/acceptance.py`：本机运行验收（启动服务、跑测试、HTTP 业务检查）。
- `assignment3/technical.py`：分章节生成技术报告（需求 / 架构 / 交付 / 测试 / 审查）。

## 依赖

- 依赖 `integration/` 中的共享模块（`models.py`、`schemas.py`、`storage.py`、`windows_io.py`）。
- 由 `integration/workflow.py` 的 `technical_report`、`project_probe`、`project_clarify`、`project_build` 节点调用。

## 验证

```bash
.\.venv\Scripts\python.exe -m pytest -q
```
