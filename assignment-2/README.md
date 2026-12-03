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
.\scripts\run.ps1 submit T-001 "产物已生成，路径：src/bookstore/models.py"
.\scripts\run.ps1 accept T-001 --reviewer "人工验收人"
```

失败任务使用 `retry`；暂停/恢复必须记录原因和审批人。运行数据默认写入 `data/orchestration.sqlite3`。

## 当前限制

`start` 只记录调度状态。`run` 调用已注册的执行器。

## 首个真实执行任务

运行 `.\scripts\run.ps1 run T-001`。执行器从本地模板生成数据模型和存储模块，对两个文件进行 Python 语法解析并写出证据。产物位于状态库旁的独立尝试目录。检查证据后使用 accept 命令登记验收，解锁下一任务。当前 T-001 至 T-005 已接入本地执行器。按计划顺序逐项运行和验收。每次生成的文件分别保存在对应任务的尝试目录中，T-001 至 T-005 全部验收通过后，运行 `.\scripts\run.ps1 assemble` 汇集源文件。组装命令会输出书店代码目录。




## 模型计划和执行

使用 decompose 生成计划，随后通过 --plan 和 --db 选择对应计划与独立状态库。例如：

    .\scripts\run.ps1 --plan data/agent-plan.json --db data/agent-run.sqlite3 status

模型任务通过 agent-run 执行。验收人应查看真实产物和任务验收条件，再使用 accept 登记结果。模型产物的哈希会在验收时重新核对。任务执行失败可通过 retry 后重新运行。
