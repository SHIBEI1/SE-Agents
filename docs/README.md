# 公共文档

本目录存放小组共用的文档。

- [人工引导式倒三角收敛](human-funnel.md) 介绍三轮决策、冻结、受控变更与校园示例。
- [需求—设计—任务—测试验收矩阵](acceptance-matrix.md) 说明按需求汇总验收状态、证据与缺口的规则和展示位置。
- [design-v2.md](design-v2.md)：v2.0 设计报告（黑板驱动的多智能体创意论证方案）。

## 模块与代码对应

| 课程职责 | 从输入到输出 | 主要实现 |
| --- | --- | --- |
| [Part-1](../assignment-1/README.md) | 想法 → 多体讨论 → 建设方案 → 多方评价 → 需求规格确认 → 设计规格 | `assignment1/deliberation.py`、`discussion_ui.py`、`integration/workflow.py` |
| [Part-2](../assignment-2/README.md) | 设计规格 → PM Agent 任务分解 → 编排器生成依赖图、排期和执行看板 → 交接包 | `orchestrator/contracts.py`、`integration/planning.py`、`engineering_ui.py`、`task_execution.py` |
| [Part-3](../assignment-3/README.md) | 汇集Part-1、Part-2与可选构建的执行记录 → 流程图、运行观测、执行交互、追溯复盘 | `assignment3/observability/`、`flow_graph.py`、`flow_canvas.html` |
| [集成层](../integration/) | LangGraph 调度、模型调用、SQLite 持久化、工作台与 CLI | `service.py`、`models.py`、`storage.py`、`app.py`、`cli.py` |

### 跨模块的两条数据路径

- **业务交接**。工作台用 [spec_adapter.py](../integration/spec_adapter.py) 在内部 `DesignSpecification` 和标准 JSON 之间转换，复用独立编排器的校验与计划映射。Part-2另有独立审批页、执行看板和 CLI。二者通过文件交换数据，各自保存执行状态。字段、版本、校验步骤见[接口契约 v1.0](../assignment-2/docs/接口契约-Part1到Part3-v1.0.md)。
- **过程观测**。工作台从 SQLite 和黑板快照生成只读视图，覆盖讨论、任务与构建。Part-3保留 `technical.py`、`project.py` 和 `acceptance.py` 支撑技术报告及下游完整开发链路演示。数据流、归因、复盘与演示见[可观测框架设计与原型实现](observability-framework.md)。

## CI 与三档评测

从仓库根目录执行。使用 Python 3.11，建议安装 Node.js 24 以运行 JavaScript 与静态项目测试。CI 在 push 和 pull_request 时运行以下命令，并上传名为 `mock-benchmark` 的评测报告。

~~~sh
uv sync --locked
uv run ruff check integration assignment-1 assignment-2/src assignment-3 tests conftest.py
uv run ruff check scripts/run_benchmark_suite.py scripts/compare_deliberation_mock.py
uv run pytest -q
uv run python scripts/run_benchmark_suite.py --mock --check
~~~

省略模式参数时使用离线模拟。脚本对每个案例分别运行强制完整研讨和自动分流，两次使用相同的需求输入，分别建立临时 SQLite 工作区。脚本按流程逐项回答门禁，模拟决定标记为 `demo`。它不会启动生成项目或调用真实模型。报告写入 `data/benchmarks/mock/benchmark.json` 和 `benchmark.md`，可用 `--output-dir` 指定其他位置。旧脚本 `scripts/compare_deliberation_mock.py` 仍提供逐行 JSON 摘要。

| 案例 | 输入来源 | 自动档位 | 关注点 |
| --- | --- | --- | --- |
| 01-calculator-or-todo | assignment-2/specs/arithmetic-design.json | direct | 四则运算、除零错误 |
| 02-campus-study-space | integration/benchmark_fixtures.py | modular | 公开空间筛选与来源时效两个模块 |
| 03-meeting-room-booking | integration/benchmark_fixtures.py | deliberate | 并发预约冲突、取消和记录 |

`--check` 要求六组均完成、路由符合预期、计量完整且未超预算。脚本对设计规格执行结构、冻结范围和追溯校验，对计划复核确认指纹、依赖和交付约束。离线模式还核对生成的需求是否覆盖案例关键词。轻量案例的调用次数须至少下降 50%，输入与总 Token 须分别至少下降 30%。降幅按同一案例的强制完整研讨结果计算。模拟 Token 来自本地估算，缓存输入为 0，不能据此推断实际费用或缓存收益。

### 真实评测

仅在交互终端显式传入 `--real` 时读取环境变量和根目录的 .env，并调用已配置的模型，可能产生费用。脚本打印门禁请求，操作者按请求输入 value 的 JSON 对象和理由。留空或提交 `{"stop":true}` 会中止评测。默认输出目录为 `data/benchmarks/real/`。每轮最多 64 次请求，Token 预算 400,000，运行预算 900 秒，串行执行且不自动扩容。六轮最多 384 次请求，合计 Token 预算 2,400,000。预算由现有工作台在请求前估算并预留，供应商的实际计量与费用可能有所不同。未完成六组时请勿使用旧报告作为本轮结果。

### 复杂度基线

Ruff 启用 C901，McCabe 上限为 15。首轮扫描定位到 32 个历史文件中的 48 个函数。pyproject.toml 按单个文件列出例外，TODO 标注具体函数。文件级豁免也会覆盖同文件后来加入的函数，修改这些文件时可运行下列命令复查，拆分达标后移除对应例外。

~~~sh
uv run ruff check --isolated --select C901 --config "lint.mccabe.max-complexity=15" integration assignment-1 assignment-2/src assignment-3 tests conftest.py scripts/run_benchmark_suite.py scripts/compare_deliberation_mock.py
~~~

Windows 下若 Python 3.11 在加载可编辑安装的 .pth 时报告 GBK 解码错误，可使用纯英文检出路径，或将该虚拟环境内 .pth 的项目路径转换为相对于 site-packages 的等价路径。重新构建可编辑安装后可能需要再次处理。
