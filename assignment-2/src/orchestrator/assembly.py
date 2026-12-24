"""Assemble accepted outputs after checking every manifest."""

from pathlib import Path

from .engine import TaskStatus
from .plan import PlanError


def assemble(engine, artifact_root: Path, *, project_name=None, output_dir=None) -> Path:
    return _assemble(engine, artifact_root, TaskStatus.DONE, project_name, output_dir)


def assemble_trial(engine, artifact_root: Path) -> Path:
    """Collect verified non-human outputs separately from signed deliveries."""
    if not engine.trial:
        raise PlanError("请使用试跑状态库")
    engine.verify_trial_checkpoint()
    records = engine.records
    pending = [t["id"] for t in engine.plan["tasks"] if t["type"] != "human"
               and records[t["id"]].status != TaskStatus.ARTIFACT_VERIFIED]
    if pending:
        raise PlanError("仍有任务等待依赖或人工处理：" + "、".join(pending))
    return _assemble(engine, artifact_root, TaskStatus.ARTIFACT_VERIFIED, "preview", None)


def _assemble(engine, artifact_root, required_status, project_name, output_dir):
    records = engine.records
    files = {}
    name = project_name or engine.plan.get("project_name") or (
        "bookstore" if engine.plan.get("plan_id") == "PLAN-BOOKSTORE-001" else "project"
    )
    if name in {".", ".."} or Path(name).name != name:
        raise PlanError("项目目录名无效")
    project = Path(output_dir) if output_dir is not None else artifact_root / name
    for task in engine.plan["tasks"]:
        task_id = task["id"]
        record = records.get(task_id)
        if task["type"] == "human" or not record or record.status != required_status:
            continue
        attempt = artifact_root / task_id / f"attempt-{record.attempts}"
        evidence = attempt / "evidence.json"
        if record.result != str(evidence) or not evidence.resolve().is_relative_to(artifact_root.resolve()):
            raise PlanError(f"{task_id} 缺少对应执行记录")
        engine._verify_evidence(task, record.result)
        for relative in task["outputs"]:
            destination = (project / relative).resolve()
            if not destination.is_relative_to(project.resolve()) or destination in files:
                raise PlanError(f"产物路径越界或重复：{relative}")
            files[destination] = (attempt / relative).read_bytes()
    if not files:
        raise PlanError("没有已验收的产物")
    for destination, data in files.items():
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    return project
