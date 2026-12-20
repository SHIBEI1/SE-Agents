# Milestone 1 离线交付报告

仓库 SE-Agents-v2，分支 `薛道民-optimize-deliberation-v2`，起始提交 `c06f784`。按 T-01 至 T-04 顺序实施和验证。本报告按任务拆分，同一文件可能在多个任务中修改。

## 验证环境和命令

Windows、Python 3.11.18、pytest 9.2.0、Ruff 0.17.6。原虚拟环境的 editable 路径文件含中文，Python 以 GBK 解码失败，已在该虚拟环境内改用 ASCII 转义表示原路径。使用 uv 本机缓存离线补装 pytest 和 Ruff，未改 pyproject.toml、uv.lock。测试使用 Mock、模拟响应和本机验收，未调用付费模型。未执行 uv sync --locked。

每项任务分别执行下列命令。清空模型配置环境变量，设置 PYTHONUTF8=1、PYTHONIOENCODING=utf-8，PYTEST_ADDOPTS 使用 -rs --tb=short，后续轮次另指定独立临时目录。

~~~powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check integration assignment-1 assignment-2/src assignment-3 tests conftest.py
~~~

| 任务 | 全量 pytest 最终结果 | 时间 | Ruff |
|---|---|---:|---|
| T-01 | 365 passed, 1 skipped, 0 failed | 872.72 s | All checks passed! |
| T-02 | 373 passed, 1 skipped, 0 failed | 514.18 s | All checks passed! |
| T-03 | 375 passed, 1 skipped, 0 failed | 468.59 s | All checks passed! |
| T-04 | 378 passed, 1 skipped, 0 failed | 460.42 s | All checks passed! |

四次均跳过 tests/test_project_build.py 第 587 行的符号链接检查，当前 Windows 用户没有创建符号链接的权限。各轮计数包含前序测试，不能累加。T-01 首次遇到循环导入，拆出纯校验模块后解决。首次完整运行有 1 项 Node 错误输出解码失败，启用 Python UTF-8 模式后通过。T-02 首轮 9 项失败均因旧 Mock 允许省略 idea，修复后全量通过。

## T-01 组装和签收

- 改动文件包括 assignment-2/src/orchestrator/ 下的 assembly.py、engine.py、quality.py、quality_checks.py，assignment-2/tests/test_engine.py，integration/ 下的 planning.py、schemas.py、workflow.py、mock.py、task_execution.py，以及 tests/test_engineering.py。
- 从计划读取已完成的非人工任务，核对证据文件路径、声明清单和 SHA-256，再组装。保留原书店默认输出目录。独立入口与工作台共享质量指标、五维评分校验和文件证据校验，保留各自的持久化与调度入口。工作台按必需需求计算覆盖，默认允许一次质量驱动的重新分解，原有上游冲突修复仍保留。
- 产物写到工作区数据库旁的 artifacts/运行编号/任务编号/attempt-N。签收核验实际字节、清单、黑板摘要及原始交付内容。人工任务仍要求书面依据。
- 额外执行 `.\.venv\Scripts\python.exe -m pytest -q assignment-2/tests tests/test_task_management.py`，34 passed。非书店自定义输出、修改文件、删除证据和低分检查进入回归。
- 限制包括旧 Mock 可返回无评分的 findings，真实模型启用质量检查时必须提供五维结果。缺少文件证据的历史非人工任务可读，签收前需重新生成产物。未实调远程五维审核。

## T-02 复杂度分流

- 改动文件包括 assignment-1/assignment1/ 下的 complexity_router.py、deliberation.py，assignment-3/assignment3/technical.py，integration/ 下的 schemas.py、service.py、workflow.py、cli.py、app.py、prompts.py、mock.py，以及 tests/test_complexity_router.py。
- 自动分类采用保守规则，实际档位和原因随黑板保存。轻量路径只向 PM 请求一个方向，模块化路径执行一轮发散及语义去重。均保留可行性检查、四角色评分签署、H3 冻结、显式需求确认及追溯校验。轻量报告合并架构、交付计划、测试生成，保留独立评审。完整研讨沿用既有流程。
- `.\.venv\Scripts\python.exe -m pytest -q tests/test_complexity_router.py -s` 首轮对照 23 对 36 未达标，合并报告后复测 direct 18、modular 28、deliberate 36 次。轻量路径减少 50%。最终全量含新增约束分类用例。另核对 `.\.venv\Scripts\python.exe -m integration.cli start --help` 的 --tier 参数。
- 仅四则运算 Mock 案例验证调用降幅。确认操作由测试模拟。自动识别完整附件使用 DesignSpecification JSON 校验，普通 Markdown 草稿保守处理。轻量及模块化路径启用人工漏斗以保留 H3 确认。

## T-03 上下文与缓存用量

- 改动文件包括 integration/ 下的 context_budget.py、models.py、schemas.py、budgets.py、storage.py、service.py，tests/test_context_budget.py 和 scripts/compare_context_mock.py。
- 只裁剪发送副本。保留待核查异议和当前版本证据，折叠非焦点已关闭异议，移除流转历史。完整对象留给本地引证校验。系统前缀固定，动态反馈进入用户消息。每次请求含修复重试均检查默认 48,000 估算输入上限，结构化折叠仍超限则在预留额度和请求前抛出 ContextBudgetExceeded。
- SQLite 增量迁移并从已有 usage 回填 cached_tokens，支持两种提供商格式。命中率按缓存输入量除以总输入量。定向 `.\.venv\Scripts\python.exe -m pytest -q tests/test_context_budget.py` 得到 2 passed。
- `.\.venv\Scripts\python.exe scripts/compare_context_mock.py` 对同一个完整研讨 Mock 分别关闭和开启请求裁剪，两侧各 36 次。用 UTF-8 字节数除以 3 向上取整估算每次系统和用户消息，累计如下。

| 每次评分请求额外注入的已关闭历史异议 | 关闭裁剪 | 开启裁剪 | 降幅 |
|---:|---:|---:|---:|
| 0 | 71,604 | 70,762 | 1.18% |
| 64 | 107,673 | 81,489 | 24.32% |
| 128 | 143,844 | 92,314 | 35.82% |

**仅 128 条合成历史的压力案例达到 30%。** 该对照隔离请求裁剪开关，历史异议由脚本在评分请求边界注入。常规样例未达到 30%，不能据此推断线上降幅、实际费用或提供商缓存命中率。总预算保持原设置。

## T-04 断点恢复和用量确认

- 改动文件包括 integration/ 下的 storage.py、models.py、service.py、app.py、presentation.py，tests/ 下的 test_substep_resume.py、test_engineering.py、test_funnel_contract.py。
- 在原有事务结果表上增加发散、评分、重评和签署的阶段、角色、输入、系统指纹及模型区分。恢复后再次执行 Pydantic 与自定义校验。命中以 cached 写入 calls，使用 call_log(run_id, include_cached=True) 查看，默认统计和额度不计入复用。连续格式错误耗尽评分重试时，显式恢复最多追加一次机会，仍受总额度限制。
- 真实模型的 Streamlit 启动与构建前显示阶段、角色绑定、初始调用上限及自动扩容上限。CLI 和 Mock 启动无需新增确认。
- `.\.venv\Scripts\python.exe -m pytest -q tests/test_substep_resume.py` 得到 3 passed。第三角色连接中断和连续格式失败两种场景均在重建服务后命中前两角色，底层只调用第 3、4 角色。两项 Streamlit 既有流程测试增加启动确认步骤后通过。
- 未真实发起计费请求，界面给出调用次数上限，未估算货币金额。异构路由不在本里程碑内。

## 保护项

git diff 核对 argumentation.py、trade_study.py、scope_contract.py、scope_repair.py、uv.lock 未改动。未更改内置 demo_data。此次验证覆盖已有离线回归与新增测试，未执行 Milestone 2、3。
