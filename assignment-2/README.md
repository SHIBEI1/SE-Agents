# Part-2 · PM Agent 任务分解与编排可视化

Part-2接收[Part-1](../assignment-1/README.md)确认的设计规格，由 PM Agent 分解任务，生成带依赖、交付物和验收条件的任务计划。人批准计划后，编排器按依赖放行任务。执行 Agent 生成文件并记录证据，人工验收通过后才解锁后续任务。

## 主工作台

选择「Part-2（导入 Design Spec 拆解编排）」并上传 `design-spec.json`，或使用「完整流程」继续已确认的设计。标准规格直接进入确认，确认后才进入任务拆解与评审。

- 计划确认前可调整依赖、工时和并行上限。「任务依赖图」支持选中任务、查看完成标准、高亮关键路径和阻塞传播。「执行批次与时间」的甘特图区分计划工时和执行状态。
- 确认计划后，在「追溯与导出」下载标准交接包 ZIP。解压后按[接口契约 v1.0](docs/接口契约-Part1到Part3-v1.0.md)核验。尚未全部人工验收时，快照仍可核对，但就绪标志为 `false`。
- [Part-3](../docs/observability-framework.md)在工作台整合任务 DAG、执行交互与版本复盘。下面的独立原型使用自己的数据库，工作台不会自动合并独立看板的运行日志。

## 独立试跑与修改

从仓库根目录启动独立规格页和看板，沿用仓库的 Python 环境和模型配置。无需启动Part-1、Part-3服务。下方命令中的计划路径换成实际下载的文件。

1. 在规格页生成计划，可上传上一版计划对照直接改动、下游影响和复用候选。核对后勾选确认，填写审核人和理由，下载批准版计划。
2. 用批准版启动执行看板。选择「开始一键试跑」，自动执行依赖已满足的非人工任务。文件校验通过会解锁后续自动任务。人工节点保持未签收，依赖人工节点的任务会等待。
3. 试跑状态独立存放在看板数据库旁的 `.trial.sqlite3` 文件中。用同一计划和数据库重启后可点「继续试跑」，重新校验既有文件，再重试失败节点。不同版本不能沿用原断点。
4. 全部非人工任务完成后，到页面提示的 `preview` 目录打开或运行项目。文件校验不证明功能通过，正式签收仍需在正式流程中进行。
5. 正式完成的任务可选填复验说明、与 Agent 讨论。唯一的末端人工任务完成后可在「整体验收」生成修订草案。预览变更、确认当前版本，再启动隔离试跑。修改原草案会使确认失效。

## 独立原型工作流程

1. **载入规格**。`parse_design_spec` 校验标准 JSON，或用 `DesignSpecification` 校验旧版内部格式，再展示需求编号、优先级和验收条件。
2. **分解、审核与修订**。LangGraph 调度三个角色。分解角色生成计划，审核角色结合覆盖检查给出五维评分和意见，修订角色据此修改计划。角色共用已配置的模型，通过结构化数据交接。默认评分阈值为 90，网页默认允许一次自动修订。
3. **人工批准计划**。程序校验任务结构、依赖无环、需求编号和实现及验证覆盖。若只有模型评分未达阈值，网页仍允许人工填写理由后批准或退回。审批决定按审核记录保存到 SQLite。
4. **执行与验收**。已批准计划可以交给执行看板。编排器只放行前置任务均完成的任务。执行后生成文件和证据。通过验收需要核对文件清单和 SHA-256，并填写验收说明。失败任务可退回或重试。
5. **导出**。网页可下载已批准任务计划、模型审核记录和人工审批记录。模块间交接包沿用 [接口契约](docs/接口契约-Part1到Part3-v1.0.md)。

## 本机演示

| 页面 | 用途 |
| --- | --- |
| [规格与审批](http://127.0.0.1:8514/) | 默认载入四则运算示例，也可上传自己的 JSON |
| [四则运算编排看板](http://127.0.0.1:8515/) | 展示已批准计划、任务依赖、状态、执行和验收 |

四则运算案例已实际生成 9 个任务，模型审核从 86 分修订到 88 分，随后由人批准。可在规格页载入已有记录进行演示，也可亲自触发一次新的模型分解。看板的可选成果总览支持拖动任务卡、查看依赖及卡片详情。拖动只改变图上的位置。

这两个地址只适用于本机已启动的服务。示例输入、已保存审核、批准文件、数据库和各次运行产物保存在本地彩排目录，克隆仓库后需另行取得或生成。四则运算案例已验证到计划批准和看板载入，尚未完成应用制作和整体验收。此前 Todo 彩排已验证组装网页的新增、编辑、勾选、筛选和刷新恢复。

## 从仓库启动

使用 Python 3.11。在仓库根目录按[团队技术规范](../docs/technical-standards.md)用 `uv sync` 准备共用环境。模型配置从进程环境或仓库根目录的 `.env` 读取 `DEEPSEEK_API_KEY`（可选 `DEEPSEEK_MODEL`），也支持 `MODEL_BASE_URL`、`MODEL_API_KEY` 和 `MODEL_NAME`。

### 规格输入与批准

从仓库根目录运行。页面自带四则运算规格示例，也可上传工作台下载的「已确认设计规格 JSON」或接口契约 0.1 的 JSON。可选的 `HOMEWORK2_SAMPLE_SPEC` 环境变量用于替换示例文件。

```powershell
uv run streamlit run assignment-2/src/orchestrator/spec_web.py --server.address 127.0.0.1 --server.port 8514
```

如要复用本次记录，在规格旁放置 `arithmetic-review-bundle.json`；如同时放置同一计划的 `arithmetic-approved-plan.json`，页面可从中恢复批准人。旧导出未包含原因和时间时，页面会说明。原始审核包与已批准计划是两种文件，导入执行时使用后者。

### 执行看板

另开 PowerShell，在仓库根目录运行：

```powershell
uv run python -m orchestrator.dashboard --plan D:/demo/arithmetic-approved-plan.json --db D:/demo/arithmetic-run.sqlite3 --port 8515 --show-summary
```

每份计划使用独立状态库。启动时会恢复上次中断的运行记录，因此同一个状态库只启动一个执行看板。`--show-summary` 默认关闭；启用后显示成果总览和可拖动依赖图。启用与否均沿用同一任务数据和交接格式。

### 命令行备用入口

从 `assignment-2/` 运行，并把 `src` 加入 `PYTHONPATH`：

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m orchestrator validate
python -m orchestrator quality-decompose D:/demo/arithmetic-product-spec.json --output D:/demo/review-bundle.json
python -m orchestrator confirm-plan D:/demo/review-bundle.json --reviewer "审核人" --output D:/demo/confirmed.json
python -m orchestrator --plan D:/demo/confirmed.json --db D:/demo/run.sqlite3 status
python -m orchestrator --plan D:/demo/confirmed.json --db D:/demo/run.sqlite3 agent-run T-001
python -m orchestrator --plan D:/demo/confirmed.json --db D:/demo/run.sqlite3 accept T-001 --reviewer "验收人" --evidence "实际核对的文件和结果"
```

命令行 `confirm-plan` 只接受已达到质量门槛的记录。网页允许对硬性检查通过但评分不足的计划登记人工决定。`start` 只更新调度状态，`agent-run` 才调用模型。`run` 与 `assemble` 是历史书店模板演示命令；当前组装功能仍绑定书店。

## 代码入口

| 文件 | 职责 |
| --- | --- |
| `src/orchestrator/spec_web.py` | 规格输入、审核记录展示和人工批准 |
| `src/orchestrator/quality.py` | LangGraph 分解、审核、修订和续审 |
| `src/orchestrator/plan.py` | 计划、需求引用、依赖和产物路径校验 |
| `src/orchestrator/engine.py` | 任务状态、依赖解锁、SQLite 事件与人工验收 |
| `src/orchestrator/agent.py`、`agent_executor.py` | 模型调用、文件生成和执行证据 |
| `src/orchestrator/dashboard.py` | 执行看板和可选成果图 |
| `src/orchestrator/contracts.py` | 规格导入与模块间交接包 |

规格页使用 Streamlit，执行看板使用 Python HTTP 服务。模型调用通过 OpenAI SDK 复用工作台的 DeepSeek 或 OpenAI 兼容配置。项目交付后，可用 `uv run se-agents inspect-handoff <交接目录>` 核对任务、产物哈希和人工验收记录。核对结果中的 `ready_for_acceptance` 才能判断交接就绪情况。应用行为验收属于可选的下游构建演示。

## 测试

在仓库根目录运行 `uv run pytest -q assignment-2/tests`。现有测试使用临时状态库和模拟模型，覆盖依赖阻塞、重复启动、重启恢复、证据校验及交接契约。

## 网页自动验证与返工

正式执行和试跑仍使用不同的数据库。原计划和确认后的修订版均可从独立看板试跑。对根目录含 index.html 的静态网页，生成后使用 Node、Playwright 和 Edge 测试。需能从 Node 加载 playwright 包（可设置 NODE_PATH）。检查脚本通过浏览器拦截请求，以虚拟站点提供本地文本资源，阻止外部资源请求。只适合纯前端项目。不要将生成代码作为探针在主机上运行。

默认检查加载、浏览器错误和页面宽度。业务检查需在启动看板前设置可信的本地场景文件，例如在仓库根目录运行以下 PowerShell 命令。

~~~powershell
$env:SE_TRIAL_SCENARIO = (Resolve-Path assignment-2/specs/arithmetic-check.cjs).Path
~~~

上述脚本仅适用于每轮十题的练习需求。切换项目请清除该环境变量或使用匹配的可信脚本。场景以 Node 权限执行，只使用本人审核过的脚本。可用 SE_TRIAL_REPAIR_FILES 限制可改源码，多个相对路径用分号分隔，例如 js/app.js。默认允许代码任务中的 HTML、JS、MJS、CSS。测试任务文件不交给模型修改。

每次试跑单个失败生成任务最多额外重试两次。浏览器失败会将可编辑源码、规格及诊断发送给已配置的模型，最多两轮修复，额外消耗模型额度。对每版执行相同检查，记录在试跑产物目录 checks/<批次>/report.json，修复版在同级 revision-N。preview 保留原件。通过后仍需人工核对，不自动签收，不自动运行生成项目自带的 Node 或 Python 测试。未配置浏览器时查看运行提示，不算通过。

[真实模型试跑与返工报告](docs/auto-trial.md)
