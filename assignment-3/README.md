# Part-3 · 全流程可观测框架设计与原型实现

Part-3把[Part-1](../assignment-1/README.md)的方案论证、需求与设计确认，以及[Part-2](../assignment-2/README.md)的 PM Agent 任务分解、编排与执行放在同一条可追溯链路中。可选的项目构建和本机验收作为下游演示保留。

[架构设计与原型说明](../docs/observability-framework.md) · [接口契约 v1.0](../assignment-2/docs/接口契约-Part1到Part3-v1.0.md)

## 从已有会话开始

在仓库根目录运行以下命令。首次启动默认工作区后，可打开内置历史任务，无需模型密钥即可查看已有记录。

```bash
uv sync --locked
uv run streamlit run integration/app.py --server.address 127.0.0.1 --server.port 8501
```

点击右上角「可观测面板」。桌面端可拖动左边缘调整宽度，窄屏时可收起面板返回主区。运行中当前标签每秒刷新，流程图保留平移与缩放位置。

| 标签 | 可回答的问题 | 操作 |
| --- | --- | --- |
| 流程图 | 哪个阶段或依赖卡住了后续任务？ | 按分组跳转、搜索节点，查看关键路径、返工、异常及节点详情 |
| 运行观测 | 哪些请求耗时长、消耗多？ | 按阶段、角色、状态筛选调用，核对 Token、缓存、预算和活动 |
| 执行交互 | 现在需要谁做什么？ | 查看待答问题和可执行任务，按状态停止、继续或转到主区核对验收 |
| 追溯复盘 | 哪个版本改变了需求或计划？ | 对比同一会话两个版本，查需求与任务来源，下载 Trace JSON 和 Markdown 复盘 |

主区还提供Part-1的评分、辩论与版本演化视图，以及Part-2的可交互任务 DAG 和甘特图。打开面板、查版本或导出不会重新运行模型。只有显式执行操作才会提交到工作流。

## 实现位置

| 路径 | 职责 |
| --- | --- |
| [observability/](assignment3/observability/) | `schema.py` 定义追溯包，`collector.py` 汇集记录，`diff.py` 对比版本，`postmortem.py` 生成指标与复盘，`panel_ui.py` 和 `charts.py` 展示面板与离线图表 |
| [flow_graph.py](assignment3/flow_graph.py)、[flow_canvas.html](assignment3/flow_canvas.html) | 将阶段、任务依赖、文件生成和修复投影到全局画布 |
| [build_ui.py](assignment3/build_ui.py)、[handoff.py](assignment3/handoff.py) | 展示构建事件与文件进度，核对交接目录及产物摘要 |
| [技术报告](assignment3/technical.py)、[项目生成](assignment3/project.py)、[本机验收](assignment3/acceptance.py) | 保留完整开发链路演示。确认方案后生成文件，按所选设置执行测试、服务启动和 HTTP 检查 |

## 离线复盘与验证

替换 `RUN_ID` 为工作台会话编号。若使用独立数据目录，在 `trace` 前传入 `--data-dir 目录`。

```bash
uv run se-agents trace RUN_ID --format json
uv run se-agents trace RUN_ID --format markdown
uv run pytest -q tests/test_observability_store.py tests/test_observability_postmortem.py tests/test_observability_cli.py tests/test_flow_graph.py tests/test_visual_components.py
```
