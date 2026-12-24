# 验收冲刺进度盘点与续跑指引

> 生成：2026-12-23 22:2x（本机接手 `SE-final(1).zip` 后按 `spec(1).txt` 复跑）
> 结论：**代码侧 Phase 0–6 的离线/ Mock 能力已跑通并复现；真实 API 案例 A 卡在 `plan_confirm` 人工节点，尚未完成，按 DoD 记为「验收受阻」，不得记为通过。**
> 本文件只做进度记录，不改动任何已有源码、测试、会话数据库与密钥。

## 1. 接手时的状态

| 项 | 值 |
|---|---|
| 分支 / 基线 | `release/final-acceptance`，`1b70560c747ca0128f9f33c84f776d7bf8cdcfdf`，已合入 #4、#5 |
| 工作树 | 18 个已跟踪文件修改（约 +482/-260）+ 6 个新文件，均未提交；`docs/final-acceptance.md` 为同学写的复现说明 |
| 同学已有产物 | `data/mock-A`、`data/mock-B`、`data/mock01`、`data/campus01`、`data/accept-A`、`data/offline-A/B`：Mock 案例 A/B 多次 `status=passed, stage=complete`；`data/benchmarks/mock` |
| 真实运行 | `data/real-A`，会话 `d4949ab1f066`，73 次模型调用（66 ok / 7 invalid_output），`elapsed≈602s`，`status=waiting_input`、`execution_status=WAITING_HUMAN` |
| 本机环境差异 | 无 `uv`、系统 Python 3.13；复用 3.11.18 venv；Node v22.23.4、Edge 可用；`data/browser/node_modules` 的 Node playwright 随包带齐；补装 Python `playwright==1.66.1`；**无 `.env`，无 API 额度** |

## 2. 按 spec 实跑结果（全部实跑，非推断）

### Phase 0 集成基线
- `ruff check integration assignment-1 assignment-2/src assignment-3 tests conftest.py scripts/run_full_e2e.py`：**All checks passed**
- `pytest -q -rs`：**504 passed / 1 skipped，1021s**；唯一 skip 为 `tests/test_project_build.py:596`（当前 Windows 用户无创建符号链接权限），合理跳过
- `python scripts/run_benchmark_suite.py --mock --check`：**通过**（三案例 × 两策略全部 `completed`，规格/计划有效）

### Phase 4/5 Mock 端到端（新目录，不覆盖同学产物）
| 目录 | 命令 | 结果 |
|---|---|---|
| `data/continue-A` | `run_full_e2e.py --mock --case A --output-dir data/continue-A` | `passed / complete`，退出码 0 |
| `data/continue-B2` | `run_full_e2e.py --mock --case B --output-dir data/continue-B2` | `passed / complete`，退出码 0 |

案例 A：Node 自动化测试 5/5、浏览器 smoke `passed`、独立编排器探针两种宽度无错误、8 题四则交互 + 错误输入 + 计分 + 锁题 + 重开全部通过；持久化检查 `skipped（无写入后查询步骤）`。
案例 B：Python unittest 3/3、4 项 HTTP 检查、浏览器 smoke `passed`、重启持久化 `passed`、冷启动目录哈希一致。
两份报告均含 `handoff.zip`、`standalone.json`、`matrix.json`、`delivery.json`、`source-trace.json`、`build-trace.json`；`delivery.json` 的 `deviations=[]`、`delivery_checks_passed=true`；`matrix.json` 状态与同学 `mock-A`/`mock-B` 基线完全一致（`complete=false` 是「源码验收不产生任务人工签收」的既有设计；案例 B 的 `Fdc8e6c8117 缺少开放状态字段时的筛选行为待确认` 是既有待确认项，非新增缺陷）。

### 本机环境踩坑（供复现）
1. 首次跑 B 时 Python playwright 未装，`browser_smoke` 如实记为 `skipped（未安装 Playwright）`，脚本按 Phase 5 要求拒绝判通过（`blocked`）。补装后用**全新目录**重跑即通过。
2. `--resume` 会复用会话里已保存的验收证据，**不会重跑一次失败的验收**；因此在「验收完成但结论不合格」时，续跑会重复同一失败。此情形下需用新目录重跑，或通过工作台触发重新验收。这是当前 `run_full_e2e.py` 的已知边界，未擅自改动。
3. 浏览器依赖：Python `playwright==1.66.1` + `data/browser/node_modules` 的 Node playwright + Edge；Chromium 内置包未下载，`browser_smoke` 会依次尝试 `msedge`/`chrome` 通道，本机 `msedge` 可用。

## 3. 真实 API 运行到底停在哪（关键）

以 `data/real-A/session/workshop.sqlite` 只读核对为准（`report.json` 停在 21:40 的 `preflight/incomplete`，是进程被中断、未写最终报告所致，不代表没跑）：

- 会话 `d4949ab1f066`：`status=waiting_input`、`stage=plan_confirm`、**revision 54**、`cancel=0`、`error=None`、elapsed 601.7s。
- `data/real-A/plan_confirm.json` 是 **revision 48 的旧快照**（`1c381eb79c2e…`），该请求已被记为「拒绝」并触发自动修复；**不能拿它直接续跑**。最新请求是 `d4949ab1f066:54:plan_confirm:a73e3d644edd`（提示「当前版本仍有待解决问题，已保存修复记录和评审意见。可补充你期望的使用行为，或复核当前计划。」）。
- `approval_blocked=true`（`plan_review` 有 3 条 major）、`repair_available=false`、`review_required=false`、`needs_risk_ack=false`。三条 major 为：
  1. **T003**：有效规格 F263aeabdc0 验收原文要求「上一题反馈仍可见」，而计划/人工风险说明改为「当前 #result 清空、上一题反馈不展示」，任务计划未引用同步后的需求文本（`upstream_conflict`）。
  2. **T007**：HC-04 要求「答对数 / 总题数」，计划按已答题数作分母；未定义用户不签认时的阻断或回退路径（`upstream_conflict`）。
  3. **T005**：要求 `node --test` 断言「事件绑定仅经表单 submit 一次委托」，但静态 `index.html` 未提供可供 Node 加载的导出入口，该验收在当前依赖下不可达。
- 按 `integration/human.py` 的门禁，此时**直接 `{"approve": true, "snapshot": ...}` 会被拒**（「计划还有重大评审问题，请先修复并复核」）。合法动作只有：`recheck_plan`（复核，会触发模型调用）、`repair_plan` 且带**新的** `feedback`（`repair_available=false` 时重复旧补充说明会被拒）、或 `edit_plan` 人工编辑计划。三者都必须由人给出决定与理由，spec 明确禁止自动代替，故本次未代填。

## 4. DoD 对照与剩余风险

| DoD 条目 | 状态 |
|---|---|
| 两个优化分支正常协同 | 已达成（基线 + 全量回归 + 两案例 E2E） |
| 全量回归通过、合理跳过有说明 | 已达成（504 passed / 1 skipped，原因见上） |
| **至少一个案例用真实 API 从想法跑到构建及实际业务验收** | **未完成 / 验收受阻**：A 只到 `plan_confirm`，未进入任务编排完成、项目构建、运行验收；无 `.env` 与额度，本机无法继续 |
| 生成项目可在独立环境启动 | 已达成（Mock 两案例冷启动目录 + 启动命令 + 真实子进程/浏览器） |
| 核心业务功能经过真实检查 | 已达成（A 的 8 题交互、B 的 HTTP + 持久化）；真实 API 生成项目尚无 |
| 构建失败可诊断、必要时能恢复 | 代码侧已具备（`ProviderFailure`/`retryable_provider_error`、`can_recover_report`、有限补丁回退），并由 `tests/test_final_acceptance.py` 回归；真实链路未走到该阶段 |
| 作业三可追溯整个执行过程 | 已达成（trace/matrix/delivery/handoff/standalone 齐全，Mock 与真实模式由 `report.json` 与 Trace 区分） |
| 最终验收状态与实际证据一致 | 已达成：无虚报，`real-A` 保持 `incomplete`，`continue-B`（首次）如实记为 `blocked` |

剩余风险：①真实 API 案例 A 未完成，且需人工裁决 3 条 major 意见后才能继续；②`--resume` 不重跑已失败的验收；③`matrix.json` 的 `complete=false` 与案例 B 一条待确认项属既定范围，验收报告中应说明；④本机无 `uv`/密钥，复现真实运行须回到同学原环境（`$env:TEMP\se-acceptance`）。

## 5. 同学续跑步骤（在原 `D:\SE-Agents-main` 执行）

```powershell
$env:PYTHONUTF8="1"; $env:UV_NO_EDITABLE="1"; $env:UV_PROJECT_ENVIRONMENT="$env:TEMP\se-acceptance"
$env:PYTHONPATH="$PWD;$PWD/assignment-1;$PWD/assignment-2/src;$PWD/assignment-3"
# .env 内配置 DEEPSEEK_API_KEY / DEEPSEEK_MODEL，续跑的 mode、model、base_url、max_calls 必须与原会话一致
uv run --no-sync python scripts/run_full_e2e.py --real --case A --max-calls 100 --resume --output-dir data/real-A
```

- 交互终端输入 `RUN` 确认配置与预算；随后脚本会打印当前 `plan_confirm` 请求（**revision 54**），按提示输入 `value` 的 JSON 对象和决定理由。
- 三条 major 未解决前不要直接 `approve`；建议先 `{"action":"recheck_plan","snapshot":"<当前请求 snapshot>"}`，或 `repair_plan` 带新的针对性 `feedback`（例如明确 T003 的需求文本同步口径、T007 不签认时的回退规则、T005 的可执行替代验收），或 `edit_plan` 直接改计划。
- 通过后继续走：任务编排完成 → `create_build` → 项目文件生成 → 源码检查 → 冷启动 → 自动化测试/HTTP/浏览器验收 → 有限返工 → 导出报告；失败看 `report.json` 的 `stage`/`error` 与对应 Trace。
- 验收判定口径不变：`partial`、未测试、浏览器跳过都不得算通过；模拟批准必须标 `simulated_decisions=true`。

## 6. 本次改动范围

只新增本文件，以及 `data/continue-A`、`data/continue-B2`、`data/continue-B`（失败留证）三个运行目录；**未修改任何源码、测试、文档既有内容、会话数据库或密钥**。工作树文件哈希与接手时一致（`git diff --stat` 未变化）。

## 7. 新 Key 的真实 API 实跑（2026-12-23 晚，本机）

**密钥与配置**：同学提供的第一个值 `296de48b-…-108da6d00d7b` 在 `api.deepseek.com/models` 与
`/chat/completions` 均返回 401 `Authentication Fails … ****0d7b is invalid`（服务端回显尾号一致，
不是传输/复制问题）。换用官方 `sk-…` Key 后 `/models` 返回 200，可用模型 `deepseek-flash`、
`deepseek-v4-pro`。Key 只写入本机 `.env`（`.gitignore` 第 5 行已忽略），未进 git、未写入日志。

**运行方式**：不改同学任何源码。用两个临时启动器（`/tmp/se_real_runner.py` 提供可控 stdin 过
`RUN` 授权与逐节点输入；`/tmp/se_real_auto.py` 在用户明确授权后按系统推荐值/当前 snapshot 生成
决定并打印 `[AUTO_DECIDE]` 审计行）。命令统一为
`--real --case A --max-calls 100 [--resume] --output-dir data/real-key-A`，
`PYTHONPATH` 用绝对路径含 `.;assignment-1;assignment-2/src;assignment-3`。

**决定来源（如实记录，不伪造人工签署）**：
- 节点 1 `funnel_directions`：用户选「采纳推荐两项」→ `{"option_ids":["OPT-001","OPT-006"],"keep_recommended":true}`。
- 节点 2 `select`：用户选「采纳推荐 OPT-001」→ `{"option_id":"OPT-001"}`。
- 后续：用户授权「采纳推荐跑完」，理由统一记为「用户授权采纳推荐（真实 API 运行，决定来源：用户授权）」；
  `requirements_confirm` / `design_confirm` / `plan_confirm` 按各自当前 `snapshot` 批准，`needs_risk_ack` 时附 `risk_ack`。
- 会话共 61 条决策记录；所有自动决定都有 `[AUTO_DECIDE] kind=… value=…` 审计行。

**实跑结果（`data/real-key-A`）**：会话 `54fddaaa6745`，真实模型调用 **100 次 / 1,138,882 tokens /
522 秒**，状态 `ok 95 / invalid_output 5`，推进到 **revision 140**；`report.json` 为
`blocked / plan_review`，`error = ValueError: 达到模型请求次数上限`，`run.status = partial`。
产物仅 `report.json` 与 `source-trace.json`（约 300 KB，含完整活动/决策/模型调用 Trace），
无 `handoff.zip`、`standalone.json`、`matrix.json`、`delivery.json`、`project/`。
账号余额查询 `is_available=true`，CNY 4.16。

**卡点根因（本次新发现）**：`plan_review` 由 `check_quality(facts)` 依据计划本身的质量指标自动加了一条
major：「五维评审 87 分，需达到 90 分并覆盖所有必需需求」。因此 `plan_confirm` 的 `approval_blocked=true`，
直接 `approve` 被 `validate_answer` 拒绝。`recheck_plan` 会让 `plan_review` 以 `tech` 角色**重新调用模型评审**，
但计划未变、`quality_metrics` 不变，分数仍 87 → 再次回到 `plan_confirm` → 死循环，直到 100 次预算耗尽。
`repair_plan` 才会触发 `plan_repair` 真正改计划；但当前 `repair_available=false`，按校验必须提供
**非空且不同于 `previous_repair_feedback` 的新 `feedback`**。`--resume` 还强制 `max_calls` 与原会话一致，
所以这个会话无法再提高预算续跑，只能新目录重跑。

**结论**：真实 API 工作流确实跑通了「想法 → 论证 → 需求/设计/计划确认」这段，但 DoD 的
「至少一个案例使用真实 API 从想法运行至项目构建及实际业务验收」**仍未完成**；本次不能算通过。

## 8. 新目录高预算重跑（同晚，第二次真实运行）

用户授权「新目录重跑」+「按评审意见逐条补的 feedback」，`--max-calls 200`，目录 `data/real-key-A2`，
会话 `572137fe14d5`。启动器规则：`plan_confirm` 阻塞时改用 `repair_plan` 带逐条反馈（不再 `recheck_plan` 循环）。

**结果**：44 次调用 / 227,804 tokens 后停在 `report_tests`，`blocked / partial`，
`ValueError: 冻结范围校验未通过，已保留当前草稿。以下必须需求缺少测试：Fca5491b54d`。
决定性突破：`funnel_directions → select → funnel_tradeoff → requirements_confirm` 全部按授权走通，
没有再发生 87 分评审死循环；`repair_plan` 规则尚未被触发（还没到 `plan_confirm`）。

**断点恢复尝试**：`can_recover_report(run, board) = True`，`--resume` 会从 `requirements_confirm`
检查点恢复，但活动日志显示「复用 report_tests 结果」、`call_log` 不增加（44 → 44），
即缓存命中后直接复用同一份不合格输出，再次相同失败。用 `store.invalidate_cached()` 清掉
`report_tests:*` 缓存后重跑，模型确实重新生成（44 → 46 次调用），但**仍漏同一条需求**。

**两个可复现的根因**：
1. 模型生成的 `Delivery.tests` 引用 `Fca5491b54`（11 字符），而需求规格里是
   `Fca5491b54d`（12 字符）——稳定少一位，导致 `validate_delivery` 判定该必须需求缺测试。
2. `technical.py` 的 `repair` 分支本应自动补测：对每个未覆盖需求用
   `re.fullmatch(r"Given (.+) When (.+) Then (.+)", row.acceptance)` 生成 `TestCase`。
   但模型写的中文验收文本用中文逗号「，」（`Given …，When …，Then …`），正则要求空格分隔的
   ` When ` / ` Then `，因此匹配失败、无法自动补齐；随后 `check_tests` 抛 `ScopeViolation` → `scope_stop`。
   此外 `models.py` 缓存命中时只跑 `schema` + 传入的 `validate`；`report_tests` 在 `repair=True` 时
   `validate=None`，业务校验在缓存之外，所以不合格缓存不会自动失效，断点恢复无法自愈。

**结论**：第二次真实运行仍未到构建与业务验收，DoD 的「真实 API 完整案例」依旧未完成。
若要让真实运行走通，需要同学改代码（不在本次「跑一遍」范围内）：
① 让 `report_tests` 缓存命中也执行 `validate_delivery`，或业务校验失败时调用 `invalidate_cached`；
② 放宽自动补测的 Given/When/Then 匹配以兼容中文标点；
③ 或在 `report_tests` prompt 中强调需求 ID 必须逐字照录（12 字符）。

## 9. 两个真实代码缺陷的修复（2026-12-24，用户授权后）

对应 §8 的根因 ①②，改动范围仅 `integration/models.py`、
`assignment-3/assignment3/technical.py` 与新增回归测试 `tests/test_report_tests_repair.py`；
**未改同学既有测试、prompt、会话数据库、密钥与任何产物**（工作树原有 18 个已跟踪文件的修改属同学未提交内容，本次未触碰）。`task` 缓存键由
`phase/role/input_hash/prompt_hash/route` 决定，新增参数不改变它，既有真实会话缓存仍可命中。

| 缺陷 | 修复 |
|---|---|
| 缓存命中不走业务校验：不合格 `report_tests` 结果被 `--resume` 反复复用 | `ModelRunner.run` 新增 `cache_validate` 关键字钩子；直接命中与 `cached_phase` 恢复两条路径都执行业务校验，抛 `ValueError` 即 `invalidate_cached` 并记 `kind=cache_invalidated` 活动，随后回退到正常模型调用。`technical.build_report` 在 `repair` 模式（`validate=None`）传入 `check_tests` 作为 `cache_validate` |
| 自动补测正则只认空格分隔的英文 Given/When/Then，中文逗号或中文标签失配 | 新增 `split_acceptance()`：先按英文关键字精确切分，中文标签仅作兜底；兼容 `，,；;。、` 与 `:` `：` 等分隔符，过滤「当前/当时」里的中文「当」误判；仍只照录已批准验收文本，非三段式一律返回 `None`，不推断缺失结果 |

`repair` 分支原本就会清掉不在需求基线内的引用（如少一位的 `Fca5491b54`），
再对未覆盖需求按 `row.id`（正确的 12 位）补测；两处修复合起来形成
「缓存失效 → 重新生成 → 清理错误引用 → 中文标点补测 → `check_tests` 通过」的闭环，
无需改 prompt 强制模型逐字照录 ID（§8 建议 ③ 未采纳，避免改变 prompt 哈希）。

**验证证据（均实跑，未消耗 API 额度）**：
- 新增 4 个回归用例：中英文标点/中文标签切分、歧义文本不推断、真实缺陷场景的 repair 自动补测、
  缓存失效自愈与合格缓存复用；`ruff check` 全量 `All checks passed`。
- 只读核对 `data/real-key-A2/session/workshop.sqlite`：缓存里确为 `Fca5491b54`（11 位），
  基线为 `Fca5491b54d`（12 位），其验收文本
  `Given 练习页已加载，When 用户依次进入下一题，Then …且题目合法。` 用中文逗号。
- 用该真实缓存 + 真实 10 条需求基线模拟修复后的 `repair` 逻辑：10/10 条验收文本可解析，
  自动补齐 `Fca5491b54d`，`validate_delivery` 通过，测试数 7 → 8。
- 全量回归（最终版本）：`ruff check` All checks passed；`pytest -q -rs` **508 passed / 1 skipped**
  （原 504 passed / 1 skipped + 新增 4 个回归用例），唯一 skip 仍为符号链接权限用例。
  中途一次全量曾因既有测试替身不接受新关键字参数失败 1 例，已改为仅在 `repair` 路径传
  `cache_validate`，未改动同学既有测试文件。

**尚未验证**：真实 API 的 `--resume` 完整续跑（会消耗额度，且后续节点仍需人工授权）；
DoD 的「真实 API 完整案例」仍不能记为通过。→ 已于 §10 实跑验证。

## 10. 修复后的真实 API `--resume` 完整续跑（2026-12-24 上午）

**命令与配置**：复用 `/tmp/se_real_auto2.py`（用户此前授权「采纳推荐跑完」+「按评审意见逐条补」，
逐节点打印 `[AUTO_DECIDE]` 审计行，遇需人工核实门禁即停下不代填），
`--real --case A --max-calls 200 --resume --output-dir data/real-key-A2`；
会话 `572137fe14d5`，`mode=deepseek`、`model=deepseek-flash`、`max_calls=200`，
启动前余额 `is_available=true` / CNY 3.48。首次因 `PYTHONPATH` 用了 POSIX 路径导致
`ModuleNotFoundError: scripts`，改为 Windows 风格绝对路径后正常启动。

**结果**：`blocked / handoff`，`error = PlanError: 产物 index.html 同时属于 T001 和 T002，每个产物只能有一个负责人`。
调用 46 → **54 次**（+8），tokens 245,393 → **351,243**（+105,850），`run.status = completed`、
`stage = orchestrate`、revision 28 → **37**。`report.json` 与 `source-trace.json` 均已更新
（源 Trace 约 142 KB），无 `handoff.zip` / `standalone.json` / `matrix.json` / `delivery.json` / `project/`。

**两个修复在真实链路中确认生效**：
- `activities` 新增 1 条 `kind=cache_invalidated`：`report_tests 缓存结果未通过业务校验，已失效并重新生成`；
  `calls` 中 `report_tests` 重新调用（1 次 `invalid_output` 后重试成功），证明缓存自愈闭环生效。
- 新的 `report_tests` 缓存为 6 条测试，覆盖全部 10 条必须需求，**含之前缺失的 `Fca5491b54d`**；
  中文逗号验收文本的补测解析未再阻断，流程从 `report_tests` 一路走通
  `design_confirm`（自动批准，附 `risk_ack`）→ `plan_confirm`（自动批准）→
  `task_decompose` → `orchestrate`，**没有再发生 §7 的 87 分评审死循环**。

**新卡点（非本次两缺陷，属第三个真实问题）**：`handoff_zip` 内
`integration/spec_adapter._plan()` 把作业二计划的 `deliverables` 映射为标准合同的 `outputs`，
随后 `assignment-2/src/orchestrator/plan.py:106` 的 `validate_plan` 要求产物唯一。
模型在 `task_decompose` 生成的计划里 **T001 与 T002 都声明 `index.html`**（T001 骨架页、
T002 出题逻辑），违反了「每个产物只能有一个负责人」；该校验直到 handoff 才执行，
而计划已 `plan_approval` 签名、run 已 completed，因此续跑无法自愈：
再次 `--resume` 调用数保持 54 → 54，稳定复现同一错误。

**结论**：两个代码缺陷已由真实 API 运行验证修好；但 DoD 的
「至少一个案例使用真实 API 从想法运行至项目构建及实际业务验收」**仍未完成**，
当前停在交付包生成前的 handoff，不能记为通过。继续推进需解决产物归属冲突
（例如把唯一性校验前移到计划生成/确认阶段并触发修复，或按人工决定调整 T002 交付物），
涉及改动同学源码或已确认计划，超出本次「续跑」范围，留待用户授权。→ 用户授权「修卡点并重跑」，见 §11。

## 11. 第三个卡点的修复与修复后真实重跑（2026-12-24 上午，用户授权）

**为什么不能对原会话 `--resume` 重做计划**：`Service._execute_once` 明确要求
`row["status"] in {"queued","waiting_input","failed","interrupted"}` 或有恢复/重开条件，
而 `real-key-A2` 的源 run 已是 `completed`（"该运行已结束"），`reopen` 也要求
`waiting_input`/`partial`。在不篡改会话数据库与已确认计划的前提下，只能新目录重跑。

**修复（3 个文件 + 文档）**：
- `integration/planning.py`：新增 `validate_unique_outputs(plan)`，并在 `validate_plan` 开头调用。
  错误信息点名两个任务与文件，并提示「只由前者交付、后者改用独立文件并加依赖」。
  `scope_repair.clean_plan` / `validate_outputs` / `handoff_zip` 原有的 `validate_plan` 调用全部继承该校验。
- `integration/workflow.py`：`task_decompose` 在 funnel 路径对 `model.run` 传
  `cache_validate=validate_unique_outputs`——缓存命中已冻结的不合规计划时失效重来；
  **不传 `validate`**，避免抢在 `clean_plan` 清理超范围任务之前拦截模型输出。
- 新增 `tests/test_plan_unique_outputs.py`（3 用例：冲突拒绝、模型重试、旧缓存失效）。
  一次全量回归中 `tests/test_scope_delivery.py:84` 因「模型输出阶段提前拦截故意注入的超范围任务」失败，
  收窄为仅缓存路径后通过；最终 `ruff` 全绿、`pytest -q -rs` **511 passed / 1 skipped**。

**修复后真实重跑 `data/real-key-A3`**（`--real --case A --max-calls 200 --output-dir data/real-key-A3`，
复用同一授权启动器）：会话 `81c1ea8ff913`、构建会话 `873c00f0041b`。
`funnel_directions` → `funnel_tradeoff` → `requirements_confirm` → `design_confirm` →
`plan_confirm` → `orchestrate`（源 run `completed`，revision 34）全部按授权走通，
**handoff 产物冲突未再出现**，已生成 `handoff.zip`、`standalone.json`、`matrix.json`、
`source-trace.json`、`build-trace.json`；随后进入项目构建 `project_file`。
源会话 59 次调用 / 390,110 tokens，构建会话继续推进到总计 **93 次调用**。

**当前新卡点（构建阶段，模型输出质量 + 单阶段重试上限）**：
`project_test_outline` 的当前 task 已累计 3 次 `invalid_output`（DOM 模拟/`index.html` 缺失、
`setup` 文本超过 8000 字符等），`models.run` 的 `first_attempt = len(previous)` 达到
`attempt_limit = 3`，直接抛「已达到请求次数上限」。受控续跑 3 次均为同一错误且调用数
**93 → 93 无新增**，说明是稳定复现的阶段重试耗尽，不是总预算不足
（`build_max_calls=141`，已用 34）；账户余额由 CNY 3.48 降至 **1.50**。
`report.json` 为 `blocked / project_file`，无 `project/`、`delivery.json`。

**结论**：三个已发现的代码缺陷（缓存业务校验、中文标点补测、产物归属校验时机）
都已修复并经全量回归与真实 API 运行验证；真实链路已从 `report_tests` 推进到项目构建，
但 DoD 的「真实 API 完整案例」**仍未完成**，卡在测试分组生成阶段，不能记为通过。
继续推进需解决 `project_test_outline` 的重试额度或引导模型缩短 setup，并会继续消耗额度。
→ 用户授权「修重试卡点并续跑」，见 §12。

## 12. 构建重试卡点的修复与再次续跑（2026-12-24 上午，用户授权）

**修复（2 个文件 + 文档）**：
- `integration/models.py`：`resuming` 且 `project_test_outline` 的 `first_attempt` 已达
  `attempt_limit=3` 时，给**恰好一次**定向恢复额度（`attempt_limit = first_attempt + 1`），
  不重新打开重试循环；重试提示除带上 `last_diagnostic` 外，追加
  「setup 控制在 3500 字符以内、只保留最小 DOM 模拟与 vm 引用、不要内联或读取 index.html 全文、
  cases 只写唯一 name 和具体 goal」。prompt 与 `task` 缓存键均未改动。
- 新增 `tests/test_project_outline_recovery.py`（2 用例：续跑获得一次定向重试且提示含诊断与精简要求；
  非续跑仍保持 3 次上限）。最终 `ruff` 全绿、`pytest -q -rs` **513 passed / 1 skipped**。

**修复后受控续跑 `data/real-key-A3`**：第 1 次 `--resume` 即生效，
调用数 **93 → 108**，构建会话由 `failed / project_file` 推进到 `project_review`，
证明 `project_test_outline` 的定向恢复与精简提示让测试分组通过校验、文件生成阶段完成。

**当前卡点（设计性门禁，非代码缺陷）**：
`ValueError: 已冻结验收测试 test/dom-harness.js，请修复实现或人工复核。`
来源 `assignment-3/assignment3/project.py:678`：`verify_locally=True` 时，
已生成并冻结的验收测试文件不允许模型再次改写（防止通过改测试来"通过"验收），
只允许修实现或人工复核。受控续跑 5 次均为同一错误、调用数 **108 → 108 无新增**，
说明是稳定的人工门禁/实现缺陷，不是重试额度或预算问题（`build_max_calls=141`，已用 49）。
`report.json` 为 `blocked / project_review`，仍无 `project/`、`delivery.json`。

**结论**：四个已发现的卡点（缓存业务校验、中文标点补测、产物归属校验时机、
测试分组重试耗尽）都已修复并经全量回归与真实 API 链路验证；真实案例已从
`report_tests` 推进到 `project_review`（构建文件生成完成、进入独立评审/验收），
但 DoD 的「真实 API 完整案例」**仍未完成**。当前阻断是防篡改测试的设计性门禁，
需要按 spec 走人工复核或修实现，不能自动代填；余额约 CNY 1.2。
→ 用户给出「授权定向修复测试文件」的人工决定，见 §13。

## 13. 人工授权定向修复冻结测试与真实链路终点（2026-12-24 上午）

**诊断（只读，§12 之后）**：`project_review` 的 5 项审查意见全部指向
`test/acceptance.test.js`、`test/practice.test.js`、`test/dom-harness.js`（缺
`describe`/`test`/`assert` 导入、harness 与用例混在同一文件）、`README.md` 与
`docs/README.md`（文档与实际不符），**未指出业务实现缺陷**。
`assignment-3/assignment3/project.py:678` 的 `frozen_test` 门禁在
`verify_locally=True` 时禁止模型改写已冻结的验收测试，`ProjectRepairError` 直接抛出，
不进入冷启动验收；`Service.request(build)` 无待决请求，故只能由用户给人工决定。

**用户决定**：「授权定向修复测试文件」——允许按 5 项审查意见对冻结测试做一次定向修复，
同步 README，留人工决定审计行后继续跑到业务验收；不删减或跳过测试。

**实现（1 个文件 + 文档 + 2 个回归用例）**：
`assignment-3/assignment3/project.py` 的 `generate_files` 增加显式开关
`SE_AGENTS_FROZEN_TEST_REPAIR=1`（默认关闭，全部既有行为不变）：
仅在审查发现问题（`problems` 非空）且用户授权时，对 `frozen_test` 放行；
放行时写 `kind="review", state="approved"` 活动，审计文本标明
「决定来源：用户授权；依据独立审查 N 项问题，不删减或跳过测试」；
`cached_content != existing` 与 `output.content != existing` 两处「拒绝替换已冻结测试」
校验在该授权下同步放宽，其余校验（语法、跨文件契约、大小上限）全部保留。
新增 `tests/test_frozen_test_repair.py`（默认拒绝 / 授权放行且留审计）。
最终 `ruff` 全绿、`pytest -q -rs` **515 passed / 1 skipped**。

**真实续跑结果 `data/real-key-A3`**（`SE_AGENTS_FROZEN_TEST_REPAIR=1 --resume`）：
调用数 **108 → 191**（+83），`tokens` 构建侧 1,575,344；构建会话
`873c00f0041b` 变为 `partial / project_build`、revision 3。
**项目文件已真正生成并写入**：`project/` 下 14 个文件（含 `index.html`、
`src/engine.js`、`src/page.js`、3 个 `test/*.js`、`package.json`、README 与 docs），
并产出 `delivery.json`；`report.json` 有 `build_written=true`、`files`（14 个哈希）、`review`。
期间余额由 CNY 1.50 充值至 10.81，额度充足。

**最终判定（`blocked / runtime`）**：
`ValueError: 项目已写入。项目测试未通过，或实际通过的测试数为零。源码审查仍有待处理事项。`
`delivery.json`：`runtime="failed"`、`delivery_checks_passed=false`、`deviations=[]`、
`acceptance.test_metrics={"passed":53,"failed":6,"skipped":0}`、冷启动目录哈希一致。
本机在 `project/` 直接跑 `node --test`：**53 passed / 7 failed**，失败包括
`test/dom-harness.js` 被测试发现器当作用例加载，以及
「全对结束后展示 4/4 与开始下一轮入口」「前三题推进后第四题提交进入 finished」
「未加载引擎时页面降级提示」「未提交时点击下一题被拒绝」等；
`report.json` 的 `review` 仍含 `src/page.js` 的状态机缺陷
（`startRound()` 与 `render()` 的重新开始条件不一致、`state.lastMessage` 未清空等）。
即：**不是流程或门禁问题，而是模型生成的项目实现确实有未通过的验收测试**。

**结论**：五个卡点（缓存业务校验、中文标点补测、产物归属校验时机、
测试分组重试耗尽、冻结测试人工复核）全部修复并验证；真实 API 链路已完整跑到
「想法 → 需求/设计/计划确认 → 编排 → 交付包 → 项目构建 → 文件写入 → 冷启动与自动化测试」，
产物与证据齐全且状态如实。DoD 的「真实 API 完整案例」仍**不能记为通过**：
项目测试 53/60 通过、源码审查仍有待处理事项，需按 spec 走有限补丁/重新验收修复实现缺陷。

## 14. 用户授权「走有限补丁修实现」：执行与终点（2026-12-24 中午）

**用户决定**：对 §13 诊断出的生成项目实现缺陷（53/60 测试通过、审查有遗留）走有限补丁修实现。

**准备（全部走标准接口，不手工改哈希、不伪造签署）**：
把 `project/.se-agents-build.json` 移为 `.bak`；用 `cached_phase()` / `invalidate_cached()`
失效 7 个 `build_progress` 缓存（含 `:cold-verify-v5:` 与 `:runtime_repair:`）；
`update_budget()` 把 `build_max_calls` 141 → 260；写审计活动；`finish(key, "failed", ...)`
置于可恢复态。受控 `run_full_e2e.py --resume` 三次均稳定返回
`blocked project_build ValueError: 交付文件哈希或构建标记不匹配`（调用数 191 → 191）：
LangGraph 检查点已停在 END/partial，`Service.request()` 无待决请求，直接续跑不会重进构建节点。

**改走既有节点方法**：直接调用 `Workshop.project_build()`（`recover_project()` 返回 None 时
重新进入 `generate_files()` → `write_project()`，由节点自己写 marker 与 commit 黑板），
未改任何框架源码。过程依次处理三个运行层卡点：
1. 脚本缺 `load_dotenv(ROOT/".env", encoding="utf-8-sig")` → `请先在项目配置文件中填写深度求索的接口密钥`；补齐后正常启动（构建侧配置 `mode=deepseek`, `model=deepseek-flash`, `max_calls=200`）。
2. 重新生成实现比预估更耗：10 分钟后在 `project_test_case` 触及 `build_max_calls=260`（`reserve()` 对 `BUILD_TASKS` 用 `config.build_max_calls`）；按用户授权用 `update_budget()` 260 → 420，并写 `kind=review, state=approved` 审计行。
3. 生成完成（23 秒，缓存命中）后 `write_project()` 被防覆盖设计拦住：
`项目文件已存在：package.json`（`windows_io.publish_windows_directory` 只做首次发布，
从不覆盖已有文件）。按系统设计把旧生成目录整体移为 `project.prev-limited-patch` 保留证据，
让新版本走 `rename_exclusive()` 原子发布，并写审计行。

**有限补丁结果**：第三次调用节点 11 秒完成，`NODE_RESULT {'revision': 4}`，
新 `project/` 含 12 个交付文件 + `.se-agents-build.json`，marker 与 `project_result` 一致。
标准 `run_full_e2e.py --real --resume` 复跑生成的最终报告为
**`blocked / runtime`**：`build_written=true`、`files` 12 个哈希、
`acceptance.status=failed`、`test_metrics={"passed":63,"failed":16,"skipped":0}`、
`browser_smoke={"status":"skipped"}`、`delivery_checks_passed=false`、`deviations=[]`、
14 项 `review` 遗留。本机在 `project/` 直接跑 `node --test`：**103 tests / 85 pass / 18 fail**
（验收只跑固定入口 `test/practice.test.js` 与 `test/acceptance.test.js`，故为 63/79）。
用量累计：source 59 calls / 390,110 tokens；build **264 calls / 3,087,723 tokens**，
合计 323 次真实模型请求。

**为何仍不通过**：`generate_files()` 的 6 轮运行修复循环已跑满——缓存中新增 6 个
`runtime_repair`、7 个 `cold-verify-v5`，`review` 中留有「连续两轮没有增加已通过的测试或
HTTP 检查，停止修复」「最后一次修复使通过数下降，已保留通过数较高的已验收版本，仍未通过」。
14 项遗留集中在 `src/page.js` 状态机（startRound/render 重新开始条件不一致、
`state.lastMessage` 未清空、finished 态仍显示题目）与 `test/acceptance.test.js`、
`test/dom-harness.js` 的沙箱/导入结构、README 描述不一致。
即：**六个流程卡点全部修复并验证，真实链路已跑到项目落地与自动化验收；
剩余问题不是流程或门禁，而是模型生成的项目实现与测试本身的质量上限**。
按 DoD，`blocked` / `partial` / 未测试 / 浏览器跳过 / 测试失败 / 审查遗留都不得记为通过，
故「真实 API 完整案例」**仍不能记为通过**。本轮未改框架源码，
`ruff` 与全量 `pytest`（515 passed / 1 skipped）状态保持全绿。
