# Milestone 3 交付报告

## T-08 · CI、复杂度基线与三档评测

分支 `薛道民-optimize-deliberation-v2`，起始提交 `d14dd3d`。本次仅在本地执行离线验证。

### 改动文件与设计

- `.github/workflows/ci.yml` 在 push 和 pull_request 时使用 Ubuntu、Python 3.11、Node.js 24 和 uv，依次执行锁文件同步、Ruff、pytest 和离线对照检查，并上传评测产物。
- `pyproject.toml` 启用 C901，复杂度上限为 15。独立扫描确认 48 个历史函数分布于 32 个文件，逐文件标记 TODO。新增评测模块和测试没有例外。
- `scripts/run_benchmark_suite.py` 对三档需求各运行两次完整工作流。每组独立使用 SQLite，复核设计规格、范围契约、需求追溯与计划确认指纹，按实际调用记录汇总。离线回答标记为 demo。真实模式要求显式参数和交互确认，关闭预算自动扩容。
- `scripts/compare_deliberation_mock.py` 保留旧对比入口，补充实际档位和缓存计量。
- `integration/benchmark_fixtures.py`、`integration/mock.py` 提供与会议室业务匹配的推荐方案及并发、取消验收条件，避免沿用校园查询模板。
- `tests/test_benchmark_suite.py` 覆盖默认离线、报告、回归门槛、缺组、错误档位、预算与真实模式人工决定。
- `assignment-3/assignment3/acceptance.py`、`tests/test_cold_start_acceptance.py` 修复 Windows 隔离进程清理临时目录时的短暂占用，并验证重试边界。
- `docs/README.md`、`docs/milestone-3-report.md` 记录复现步骤、门槛和实测结果。

### 实测命令及结果

Windows，Python 3.11.18，pytest 9.2.0，uv 0.13.9，Ruff 0.17.3，Node.js 24.12.0。使用本机缓存离线同步。最终全量测试设置 PYTHONUTF8=1、PYTEST_ADDOPTS="-rs --tb=short" 和仓库外临时目录。

~~~powershell
uv sync --locked
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check integration assignment-1 assignment-2/src assignment-3 tests conftest.py
uv run ruff check integration assignment-1 assignment-2/src assignment-3 tests conftest.py
uv run ruff check scripts/run_benchmark_suite.py scripts/compare_deliberation_mock.py
uv run pytest -q tests/test_cold_start_acceptance.py tests/test_benchmark_suite.py --tb=short
uv run pytest -q
uv run python scripts/run_benchmark_suite.py --mock --check
.venv/Scripts/python.exe scripts/run_benchmark_suite.py --mock --check --output-dir data/benchmarks/repeat
.venv/Scripts/python.exe scripts/compare_deliberation_mock.py
~~~

- uv 锁定同步成功，核对 76 个包。三次 Ruff 均输出 All checks passed!，未修改 uv.lock。
- 专项测试 16 passed。虚拟环境全量 405 passed, 1 skipped, 0 failed，耗时 912.68 秒。uv 全量 405 passed, 1 skipped, 0 failed，耗时 752.73 秒。两轮为同一套测试，不累加。
- 唯一跳过项为 tests/test_project_build.py:587，当前 Windows 用户没有创建符号链接的权限。
- 两次独立评测退出码均为 0，JSON 和 Markdown 分别逐字节一致。旧入口的三个案例均为 completed。工作流 YAML 已解析并核对触发事件及命令，未在 GitHub 托管环境运行。

### 离线对照

离线模拟 · Token 为估算值，门禁决定为模拟

| 案例 | 策略 | 档位 | 状态 | 调用 | 输入 | 输出 | 缓存输入 | 总 Token | 规格有效 | 计划有效 |
|---|---|---|---|---:|---:|---:|---:|---:|---|---|
| 01-calculator-or-todo | deliberate | deliberate | completed | 36 | 46037 | 6520 | 0 | 52557 | True | True |
| 01-calculator-or-todo | auto | direct | completed | 18 | 25216 | 2955 | 0 | 28171 | True | True |
| 02-campus-study-space | deliberate | deliberate | completed | 35 | 47112 | 6570 | 0 | 53682 | True | True |
| 02-campus-study-space | auto | modular | completed | 27 | 37156 | 5773 | 0 | 42929 | True | True |
| 03-meeting-room-booking | deliberate | deliberate | completed | 36 | 48048 | 6811 | 0 | 54859 | True | True |
| 03-meeting-room-booking | auto | deliberate | completed | 36 | 48048 | 6811 | 0 | 54859 | True | True |

#### auto 相对 deliberate 的降幅

- 01-calculator-or-todo · calls 50.0%，input_tokens 45.23%，tokens 46.4%
- 02-campus-study-space · calls 22.86%，input_tokens 21.13%，tokens 20.03%
- 03-meeting-room-booking · calls 0.0%，input_tokens 0.0%，tokens 0.0%

#### 检查结果

- 通过

### 修复与限制

首次并行回归中，直接运行的 pytest 有 1 项商城样例清理失败，401 项通过，1 项跳过。Windows 在服务退出后短时间内仍占用临时目录。修复仅针对隔离测试进程的临时目录清理，遇到 WinError 32 最多尝试 5 次，其他拒绝访问或持续占用仍报错。没有重跑或跳过业务断言。最终两轮按顺序通过。

同步依赖将本地 Ruff 从 0.17.6 调整到锁定的 0.17.3。重建可编辑安装后，Windows Python 3.11 以 GBK 解码含中文路径的 .pth 失败。已将本仓库 .venv 内四条路径改为等价 ASCII 相对路径并核对导入。重新安装项目后可能需要再次处理。

离线数据只反映工作流与估算用量，不能证明真实费用、模型质量或缓存收益。模拟决定不代表用户签署。每轮真实评测限制为 64 次请求、400,000 Token 和 900 秒，未实际调用。历史 C901 例外按文件生效，后续向这些文件添加函数也需要单独复核。详细使用方法见 [运行指南](README.md)。
