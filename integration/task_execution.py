from __future__ import annotations

import hashlib
import json
import time

from assignment1.traceability import verify_delivery
from assignment3.project import check_path
from orchestrator.engine import Orchestrator
from orchestrator.source_checks import apply_patches, validate_syntax
from pydantic import Field, RootModel

from integration.models import ModelError, ModelRunner
from integration.planning import (
    TaskAssessment,
    TaskEvent,
    TaskOutput,
    fingerprint,
    transition,
)
from integration.schemas import Record
from integration.storage import BudgetLimit, Cancelled


class Edit(Record):
    path: str
    find: str
    replace: str


class PatchSet(Record):
    patches: list[Edit] = Field(min_length=1)


class FullFiles(Record):
    files: dict[str, str]


class TaskReply(RootModel[TaskOutput | FullFiles | PatchSet]):
    def resolve(self, previous):
        if isinstance(self.root, TaskOutput):
            return self.root
        if isinstance(self.root, PatchSet):
            base = {f.path: f.content for f in previous.files} if previous else {}
            files = apply_patches(base, self.root.model_dump()["patches"])
        else:
            files = self.root.files
        return TaskOutput(summary="已生成交付文件", evidence=["待实际验收"],
                          files=[{"path": k, "content": v} for k, v in files.items()])


def publish_event(service, run_id, base, board, task_id, before, action, actor, reason):
    engineering = board.engineering
    old = service.store.board(run_id, base).engineering
    engineering.events.append(TaskEvent(
        sequence=len(engineering.events) + 1, task_id=task_id, action=action,
        from_status=before, to_status=engineering.tasks[task_id].status,
        actor=actor, reason=reason, timestamp=time.time(), plan_hash=fingerprint(engineering.plan),
    ))
    for key, progress in engineering.tasks.items():
        if key != task_id and old.tasks[key].status != progress.status:
            engineering.events.append(TaskEvent(
                sequence=len(engineering.events) + 1, task_id=key, action="dependencies_updated",
                from_status=old.tasks[key].status, to_status=progress.status,
                actor="orchestrator", reason=f"前置任务 {task_id} 状态变化后重新检查依赖",
                timestamp=time.time(), plan_hash=fingerprint(engineering.plan),
            ))
    revision = service.store.publish(run_id, base, "task_update", board)
    service.store.activity(
        run_id, f"{task_id} {action}：{reason[:180]}", kind="task", subject=task_id,
        state=engineering.tasks[task_id].status,
        metadata={"actor": actor, "action": action, "from_status": before, "reason": reason[:180]},
    )
    return revision


def artifact_dir(service, run_id, task_id, progress):
    root = service.store.path.parent
    folder = root / "artifacts" / run_id / task_id / f"attempt-{progress.attempts}"
    if folder.resolve() != folder or not folder.is_relative_to(root):
        raise ValueError("产物路径异常")
    return folder


def manifest(task, progress):
    files = progress.output.files if progress.output else []
    hashes = {f.path: hashlib.sha256(f.content.encode()).hexdigest() for f in files}
    if not hashes or set(hashes) != set(task.deliverables):
        raise ValueError("缺少完整产物证据")
    return {"task": task.id, "attempt": progress.attempts, "files": list(hashes), "sha256": hashes}


def save_output(folder, task, progress):
    data = manifest(task, progress)
    folder.mkdir(parents=True)
    for item in progress.output.files:
        check_path(item.path)
        target = folder / item.path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(item.content.encode())
    with (folder / "evidence.json").open("x", encoding="utf8") as stream:
        json.dump(data, stream)
    progress.sha256 = data["sha256"]


def verify_output(folder, task, progress):
    data = manifest(task, progress)
    path = folder / "evidence.json"
    Orchestrator._verify_evidence({"id": task.id, "outputs": task.deliverables}, str(path))
    if data["sha256"] != progress.sha256 or json.loads(path.read_text(encoding="utf8")) != data:
        raise ValueError("交付证据与已保存的摘要不一致")


def update_task(service, run_id, revision, task_id, action, evidence):
    with service.worker_lock():
        row = service.store.run(run_id)
        if row["revision"] != revision:
            raise ValueError("看板版本已更新，请刷新后重试。")
        board = service.store.board(run_id)
        engineering = board.engineering
        if engineering is None or task_id not in engineering.tasks:
            raise ValueError("没有已确认的任务看板。")
        verify_delivery(board, with_plan=True)
        before = engineering.tasks[task_id].status
        progress = engineering.tasks[task_id]
        task = next(t for t in engineering.plan.tasks if t.id == task_id)
        if action == "accept" and task.kind != "human":
            verify_output(artifact_dir(service, run_id, task_id, progress), task, progress)
        if action == "start":
            progress.sha256 = {}
        transition(engineering, task_id, action, evidence)
        publish_event(service, run_id, revision, board, task_id, before, action, "human", evidence)
    return service.store.run(run_id)


def execute_task(service, run_id, revision, task_id):
    with service.worker_lock():
        row = service.store.run(run_id)
        if row["revision"] != revision:
            raise ValueError("看板版本已更新，请刷新后重试。")
        board = service.store.board(run_id)
        engineering = board.engineering
        if engineering is None or engineering.plan is None:
            raise ValueError("请先生成任务编排。")
        verify_delivery(board, with_plan=True)
        task = next((t for t in engineering.plan.tasks if t.id == task_id), None)
        if task is None or task.kind == "human":
            raise ValueError("此任务应由人工执行。")
        progress = engineering.tasks[task_id]
        if progress.attempts >= 3:
            raise ValueError("该任务已达到三次执行上限，请人工处理或调整计划。")
        before = progress.status
        transition(engineering, task_id, "start", "派发给执行 Agent")
        progress.attempts += 1
        current = publish_event(
            service, run_id, revision, board, task_id, before, "dispatch", "orchestrator",
            f"第 {progress.attempts} 次派发",
        )
        service.store.begin(run_id)
        runner = None
        try:
            runner = ModelRunner(service.store, run_id, service.config(run_id), resuming=True)
            previous = {
                key: p.output.model_dump() for key, p in engineering.tasks.items()
                if p.output is not None and p.status == "done"
            }

            base_output = progress.output if progress.attempts > 1 else None

            def check(reply):
                output = reply.resolve(base_output)
                allowed = set(task.deliverables)
                paths = [item.path for item in output.files]
                if len(set(paths)) != len(paths):
                    raise ValueError("交付文件路径重复。")
                for path in paths:
                    check_path(path)
                    if path not in allowed:
                        raise ValueError(f"文件 {path} 不在本任务交付清单中。")
                if task.kind in {"code", "test", "doc"} and set(paths) != allowed:
                    raise ValueError("尚未提供任务卡指定的全部文件。")

                for item in output.files:
                    validate_syntax(item.path, item.content)

            service.store.set_stage(run_id, "task_execute", metadata={"task_id": task_id, "attempt": progress.attempts})
            output = runner.run(
                "task_execute", "tech",
                {"任务": task.model_dump(), "设计规格": engineering.design.model_dump(),
                 "已验收前置产物": previous, "上轮产物": (
                     progress.output.model_dump() if progress.output else None),
                 "修复意见": progress.review_findings, "尝试次数": progress.attempts},
                TaskReply, check,
            ).resolve(base_output)
            progress.output = output
            save_output(artifact_dir(service, run_id, task_id, progress), task, progress)
            service.store.set_stage(run_id, "task_review", metadata={"task_id": task_id})
            review = runner.run(
                "task_review", "devil",
                {"任务": task.model_dump(), "设计规格": engineering.design.model_dump(),
                 "交付物": output.model_dump(), "前置产物": previous},
                TaskAssessment,
            )
            progress.evidence = "\n".join(output.evidence)
            progress.review_findings = review.findings
            progress.status = "review"
            progress.reason = "已生成交付物并完成独立静态审查，等待实际验收。"
            publish_event(service, run_id, current, board, task_id, "running",
                          "submit", "executor", progress.reason)
            service.store.finish(run_id, "completed")
        except Cancelled:
            service.store.finish(run_id, "cancelled")
        except (ModelError, BudgetLimit, ValueError, OSError) as exc:
            progress.status = "failed"
            progress.reason = str(exc)
            publish_event(service, run_id, current, board, task_id, "running",
                          "failed", "executor", str(exc))
            service.store.finish(run_id, "completed", str(exc))
        except Exception:
            progress.status = "failed"
            progress.reason = "执行服务异常，请检查日志后重试或人工处理。"
            publish_event(service, run_id, current, board, task_id, "running",
                          "failed", "executor", progress.reason)
            service.store.finish(run_id, "completed", progress.reason)
            raise
        finally:
            if runner:
                runner.close()
    return service.store.run(run_id)
