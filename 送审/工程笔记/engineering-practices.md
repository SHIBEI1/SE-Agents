# SE-Agents 工程规程、质量门禁与操作手册

本文档提炼 SE-Agents 团队在多模块协作、模型预算治理、代码质量门禁、AI 辅助开发及 CLI 运维中的确定性规程与硬性红线（`Never`）。

---

## 1. 统一技术栈与模块边界规程

全仓通过根目录 [`pyproject.toml`](../../pyproject.toml) 与精确锁文件 [`uv.lock`](../../uv.lock) 保持跨机一致，统一技术栈约束如下：

| 层次 | 统一选型 | 工程约束 |
| --- | --- | --- |
| 运行时与包管理 | Python 3.11（`>=3.11,<3.12`）+ `uv sync --locked` | 全模块共享单一虚拟环境与锁文件，禁止各自维护冲突版本 |
| 编排与状态持久化 | LangGraph 1.x + `langgraph-checkpoint-sqlite` + SQLite | 禁止在不同模块重复引入第二套 Agent 编排框架 |
| 数据校验与契约 | Pydantic v2 + JSON Schema（`jsonschema`） | 所有跨模块交接与模型结构化输出必须通过 Schema 强校验 |
| 模型接口 | OpenAI Python SDK 2.x（DeepSeek / OpenAI-Compatible） | 统一经 `integration/models.py` 的 `ModelRunner` 发起调用，开启 JSON Object 模式 |
| 前端与验证 | Streamlit 1.x（工作台）· Node.js 22.18+ / Playwright（前端双验） | 默认小型交付物采用 Python 标准库 + SQLite，零额外安装成本 |
| 质量门禁 | `pytest` + `Ruff`（`E4, E7, E9, F, I, C901`，`max-complexity = 15`） | CI 在 push / PR 时强制执行静态检查、单元测试与离线三档分流基准 |

---

## 2. 工程红线清单（Never）

以下禁令由程序校验、CI 门禁与团队规范共同兜底：

- **严禁绕过黑板自由传话**：下游 Agent 只能读取经 Pydantic 校验并带版本号的黑板投影，禁止把未经校验的原始长对话历史直接拼接为业务事实。
- **严禁作者自审与伪造人工签收**：任何角色不得独自关闭针对自身的 P0 硬异议；主持人、编排器与执行 Agent 严禁伪造 `human` 确认决定或绕过内容指纹校验。
- **严禁空测试与删测伪绿灯**：冷启动验收中有效用例数为 0 直接判失败；自动修复链路严禁通过删减测试断言或添加 `skip` 换取通过。
- **严禁无上限盲跑与吞掉异常**：每次调用前必须经 `Store.reserve` 预留输入+最大输出额度；遇到 401/402/超时/非法输出必须明确落盘状态并保存检查点，绝不静默降级或掩盖错误。
- **严禁凭模拟结果宣称真实质量**：Mock 离线基准与真实模型实测必须分口径记录（`mode` 与 `simulated_decisions` 字段显式区分），不得将模拟 Token 或离线通过率外推为真实账单与生产通过率。
- **严禁密钥入库与明文导出**：本地 `.env`、`data/` 均在 `.gitignore` 中排除；所有 Trace 导出与 UI 报错信息统一经 `integration/secret_guard.py` 脱敏。

---

## 3. 预算预留、缓存与自动停止细则

1. **双上限预算控制**：新建规划与构建任务可在界面分别设定**累计 Token 上限**或**每百万 Token 估算单价 + 费用上限**（填 `0` 关闭，双启时取较小值）；CLI 支持 `se-agents start idea.txt --max-tokens 500000`。
2. **事务级预留与末端保护**：每次模型请求前保守预留本次输入与最大输出用量，同时为末端评分与四角色签署保留专用配额，防止前期发散耗尽评审额度；余量不足时保存检查点并优雅暂停，调高上限后执行 `resume` 继续并累计既有消耗。
3. **子步缓存与断点复用**：模型请求按 `phase / role / input_hash / prompt_hash / route` 缓存已通过校验的结果；从历史任务点击「继续任务」或执行 `resume` 时，已通过校验的阶段结果自动复用，不重复计费。
4. **本地复用与服务端缓存分开计量**：可观测面板明确区分本地结果复用（`status=cached`，不计入调用次数）与模型服务商返回的提示词缓存命中率（`cached_input_tokens / input_tokens`）。

---

## 4. 代码复杂度治理基线（Ruff C901 ≤ 15）

仓库在 `pyproject.toml` 中开启了 McCabe 圈复杂度门禁（上限 15）：
- 历史高复杂度热点函数已逐文件登记在 `[tool.ruff.lint.per-file-ignores]` 并通过 `# TODO` 标明具体重构目标函数名；
- 关键热点函数在迭代重构中已从最高复杂度 32 降至 10 以内，每次拆解达标后即移除对应文件级豁免；
- 可随时执行以下命令扫描全仓圈复杂度分布：

```bash
uv run ruff check --isolated --select C901 --config "lint.mccabe.max-complexity=15" \
  integration assignment-1 assignment-2/src assignment-3 tests conftest.py \
  scripts/run_benchmark_suite.py scripts/compare_deliberation_mock.py
```

---

## 5. 常用 CLI 与全仓验证规程

所有命令均在仓库根目录执行（可通过 `SE_AGENTS_DATA_DIR` 或 `--data-dir` 隔离独立工作区）：

```bash
# 1. 环境初始化（锁定精确版本）
uv sync --locked

# 2. 启动统一 Web 工作台（首次启动免 API Key 即可浏览内置 v14 示例）
uv run streamlit run integration/app.py --server.address 127.0.0.1 --server.port 8501

# 3. 命令行全流程驱动
uv run se-agents start idea.md --workflow full --max-tokens 500000
uv run se-agents show <RUN_ID>
uv run se-agents reply <RUN_ID> 你决定
uv run se-agents export <RUN_ID> --format markdown

# 4. 只读脱敏复盘与跨模块交接包核验
uv run se-agents trace <RUN_ID> --format json
uv run se-agents trace <RUN_ID> --format markdown
uv run se-agents inspect-handoff <HANDOFF_DIR>

# 5. 全仓 CI 等价质量门禁（静态检查 + 自动化回归 + 三档复杂度分流基准）
uv run ruff check integration assignment-1 assignment-2/src assignment-3 tests conftest.py
uv run ruff check scripts/run_benchmark_suite.py scripts/compare_deliberation_mock.py
uv run pytest -q
uv run python scripts/run_benchmark_suite.py --mock --check
```
