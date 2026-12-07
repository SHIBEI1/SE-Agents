"""Assemble the accepted bookstore source files for local use."""

from pathlib import Path
from shutil import copyfile

from .engine import TaskStatus
from .executor import BOOKSTORE_OUTPUTS
from .plan import PlanError


def assemble(engine, artifact_root: Path) -> Path:
    records = engine.records
    files = {}
    for task_id, outputs in BOOKSTORE_OUTPUTS.items():
        record = records.get(task_id)
        if record is None or record.status != TaskStatus.DONE:
            raise PlanError(f"{task_id} 尚未验收通过")
        attempt = artifact_root / task_id / f"attempt-{record.attempts}"
        evidence = attempt / "evidence.json"
        if record.result != str(evidence) or not evidence.is_file():
            raise PlanError(f"{task_id} 缺少对应执行记录")
        for relative in outputs:
            source = attempt / relative
            if not source.is_file():
                raise PlanError(f"{task_id} 缺少产物：{relative}")
            files[relative] = source

    project = artifact_root / "bookstore"
    for relative, source in files.items():
        destination = project / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source, destination)
    return project
