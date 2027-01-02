# 模块间数据格式

[接口契约 v1.0 定稿](../docs/接口契约-Part1到Part3-v1.0.md)说明字段映射、版本、哈希、交接就绪判定和命令行示例。

- [设计规格](design_spec.schema.json)与[交接清单](orchestration_handoff.schema.json)使用 JSON Schema 2020-12，数据版本均为 `0.1`。
- [工作台适配器](../../integration/spec_adapter.py)负责标准规格往返与交接包导出。[独立编排器](../src/orchestrator/contracts.py)提供规范化、校验和计划映射。
- [工作台追溯包](../../assignment-3/assignment3/observability/schema.py)使用独立的 `WorkflowTraceBundle` 格式，版本为 `1.0`。

在仓库根目录运行独立编排器，按实际文件替换输入和数据库路径。

```bash
uv run python -m orchestrator import-spec design-spec.json --output spec.json
uv run python -m orchestrator --plan plan.json --db run.sqlite export-handoff --spec spec.json --out handoff/
```
