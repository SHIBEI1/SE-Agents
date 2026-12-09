# 作业二 · 任务编排

作业二接收产品规格 JSON，生成带依赖、交付物和验收条件的任务计划。人批准计划后，编排器按依赖放行任务。执行 Agent 生成文件并记录证据，人工验收通过后才解锁后续任务。

## 工作流程

1. **载入规格**。用作业一的 `DesignSpecification` 模型校验 JSON，展示需求编号、优先级和验收条件。
2. **分解、审核与修订**。LangGraph 调度三个角色。分解角色生成计划，审核角色结合覆盖检查给出五维评分和意见，修订角色据此修改计划。角色共用 DeepSeek，通过结构化数据交接。默认评分阈值为 90，网页默认允许一次自动修订。
3. **人工批准计划**。程序校验任务结构、依赖无环、需求编号和实现及验证覆盖。若只有模型评分未达阈值，网页仍允许人工填写理由后批准或退回。审批决定按审核记录保存到 SQLite。
4. **执行与验收**。已批准计划可以交给执行看板。编排器只放行前置任务均完成的任务。执行后生成文件和证据。通过验收需要核对文件清单和 SHA-256，并填写验收说明。失败任务可退回或重试。
5. **导出**。网页可下载已批准任务计划、模型审核记录和人工审批记录。作业间交接包沿用 [接口契约](docs/接口契约-作业1到作业3-v0.1-draft.md)。

## 本机演示

| 页面 | 用途 |
| --- | --- |
| [规格与审批](http://127.0.0.1:8514/) | 默认载入四则运算示例，也可上传自己的 JSON |
| [四则运算编排看板](http://127.0.0.1:8515/) | 展示已批准计划、任务依赖、状态、执行和验收 |

四则运算案例已实际生成 9 个任务，模型审核从 86 分修订到 88 分，随后由人批准。可在规格页载入已有记录进行演示，也可亲自触发一次新的 DeepSeek 分解。看板的可选成果总览支持拖动任务卡、查看依赖及卡片详情。拖动只改变图上的位置。

这两个地址只适用于本机已启动的服务。示例输入、已保存审核、批准文件、数据库和各次运行产物保存在本地彩排目录，克隆仓库后需另行取得或生成。四则运算案例已验证到计划批准和看板载入，尚未完成应用制作和整体验收。此前 Todo 彩排已验证组装网页的新增、编辑、勾选、筛选和刷新恢复。

## 从仓库启动

使用 Python 3.11。在仓库根目录按[团队技术规范](../docs/technical-standards.md)用 `uv sync` 准备共用环境。模型配置从进程环境或仓库根目录的 `.env` 读取 `DEEPSEEK_API_KEY`，可选 `DEEPSEEK_MODEL`。

### 规格输入与批准

从仓库根目录运行，先把示例规格 JSON 放进有写入权限的本地目录，并把下方路径替换成实际文件位置：

```powershell
$env:PYTHONPATH = "$PWD;$PWD\assignment-1;$PWD\assignment-2\src"
$env:HOMEWORK2_SAMPLE_SPEC = 'D:\demo\arithmetic-product-spec.json'
uv run streamlit run assignment-2/src/orchestrator/spec_web.py --server.address 127.0.0.1 --server.port 8514
```

如要复用本次记录，在规格旁放置 `arithmetic-review-bundle.json`；如同时放置同一计划的 `arithmetic-approved-plan.json`，页面可从中恢复批准人。旧导出未包含原因和时间时，页面会说明。原始审核包与已批准计划是两种文件，导入执行时使用后者。

### 执行看板

另开 PowerShell，在仓库根目录运行：

```powershell
$env:PYTHONPATH = "$PWD\assignment-2\src"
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
| `src/orchestrator/contracts.py` | 规格导入与作业间交接包 |

规格页已使用 Streamlit；执行看板仍使用 Python HTTP 服务，模型调用仍走 `urllib.request`。后续需要按团队规范统一到 Streamlit 和 OpenAI SDK。文件完整性校验和语法检查不能替代应用行为验收。

## 测试

在仓库根目录运行 `uv run pytest -q assignment-2/tests`。现有测试使用临时状态库和模拟模型，覆盖依赖阻塞、重复启动、重启恢复、证据校验及交接契约。
git remote remove origin