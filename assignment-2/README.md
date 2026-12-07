# 作业二任务编排原型

独立原型目录：从设计规格到任务分解，再由确定性编排器推进任务。任务状态和事件保存在 SQLite 中；产物必须经过人工验收，人工任务还要登记证据。

## 已完成的代码骨架

- `src/orchestrator/plan.py`：验证计划结构、需求覆盖和依赖 DAG。
- `src/orchestrator/engine.py`：依赖调度、状态流转、验收记录与 SQLite 持久化。
- `src/orchestrator/cli.py`：命令行操作入口。
- `task-plan-v0.1.yaml`：在线书店候选任务图。

## 使用

项目使用 Python 3.11 和 `requirements.txt` 中的 PyYAML。运行脚本默认使用当前电脑 D 盘已有的环境；如在其他电脑使用，请修改 `scripts/run.ps1` 中的解释器位置。

```powershell
.\scripts\run.ps1 validate
.\scripts\run.ps1 status
.\scripts\run.ps1 start T-001
.\scripts\run.ps1 submit T-001 "产物已生成，证据路径见 result"
.\scripts\run.ps1 accept T-001 --reviewer "人工验收人" --evidence "逐条核对结果"
```

`accept` 会检查 evidence 文件的产物集合与 sha256；证据缺失、被改动或验收说明为空都会被拒绝。
失败任务使用 `retry`；暂停/恢复必须记录原因和审批人。启动时如需把上次中断的 `running` 任务转为失败，使用 `--recover-running`。运行数据默认写入 `data/orchestration.sqlite3`。

## 当前限制

`start` 只记录调度状态。`run` 调用已注册的执行器。

## 首个真实执行任务

运行 `.\scripts\run.ps1 run T-001`。执行器从本地模板生成数据模型和存储模块，对两个文件进行 Python 语法解析并写出证据。产物位于状态库旁的独立尝试目录。检查证据后使用 accept 命令登记验收，解锁下一任务。当前 T-001 至 T-005 已接入本地执行器。按计划顺序逐项运行和验收。每次生成的文件分别保存在对应任务的尝试目录中，T-001 至 T-005 全部验收通过后，运行 `.\scripts\run.ps1 assemble` 汇集源文件。组装命令会输出书店代码目录。




## 模型计划和执行

使用 decompose 生成计划，随后通过 --plan 和 --db 选择对应计划与独立状态库。例如：

    .\scripts\run.ps1 --plan data/agent-plan.json --db data/agent-run.sqlite3 status

模型任务通过 agent-run 执行。验收人应查看真实产物和任务验收条件，再使用 accept 登记结果。模型产物的哈希会在验收时重新核对。任务执行失败可通过 retry 后重新运行。

## 本地看板

看板默认读取 `task-plan-v0.1.yaml` 和 `data/orchestration.sqlite3`，端口 8510。演示当前 Todo 计划时使用：

```powershell
python -m orchestrator.dashboard --plan data/todo-plan.json --db data/todo-run.sqlite3 --port 8511
```

看板启动时会把上次中断的 `running` 任务标记为失败，避免任务永久卡住。人工任务可在看板内开始、提交结果和验收；验收说明不能为空。

## 作业间 JSON 契约

与作业1、作业3的交接使用 `contracts/` 下的 draft 0.1 JSON Schema，详细说明见
[接口契约](docs/接口契约-作业1到作业3-v0.1-draft.md)。

```powershell
# 作业1输出 -> 作业2输入；支持 JSON，也支持带验收列的 Markdown 表格
python -m orchestrator import-spec specs/online-bookstore-srs-v0.1.md --output specs/design_spec.json

# 作业2 -> 作业3：manifest.json + spec.json + plan.json + execution.json + artifacts/
python -m orchestrator --plan data/todo-plan.json --db data/todo-run.sqlite3 `
  export-handoff --spec specs/design_spec.json --out handoff/hw2_to_hw3
```

## 测试

在 homework2 目录运行：

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q tests
```

测试使用临时目录，不修改 `data/`；模型调用在测试中被 mock，不产生 API 费用。
测试覆盖：依赖阻塞、并发启动、重启恢复、暂停/恢复、证据哈希/篡改、验收说明、计划产物路径、
模型原始响应保存和重试上下文。

## 带质量审核的计划入口

在作业二目录执行以下命令。第一步会调用已配置的模型，把候选计划、五维审核和各轮记录写入同一文件。审核分数须达标，且每条需求同时有实现和验证任务，才可进入人工确认。若显示 needs_manual，应先修改输入或候选计划并重新审核。

    .\scripts\run.ps1 quality-decompose specs/todo-example.md --output data/todo-review.json
    .\scripts\run.ps1 confirm-plan data/todo-review.json --reviewer "验收人" --output data/todo-confirmed.json
    .\scripts\run.ps1 --plan data/todo-confirmed.json --db data/todo-confirmed.sqlite3 status

确认后的计划可继续用 agent-run 或交给看板。审核记录本身不能作为 --plan 输入。
`quality-decompose` 使用 LangGraph 状态图运行分解、审核和修订节点；人工确认与执行状态仍由原有命令和状态库处理。

仓库中的作业二入口是 assignment-2。使用装有本目录 requirements.txt 依赖的 Python 3.11；启动脚本默认使用当前环境的 python，也可通过 HOMEWORK2_PYTHON 指定解释器的完整路径。
