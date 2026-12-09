"""Read and verify a homework 2 delivery before homework 3 acceptance."""

import hashlib
import json
from pathlib import Path

from orchestrator.contracts import (
    ContractError,
    content_hash,
    validate_design_spec,
    validate_handoff_manifest,
    verified_artifact_path,
)


def inspect_handoff(directory: Path) -> dict:
    def read_object(filename: str) -> dict:
        value = json.loads(verified_artifact_path(directory, filename).read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ContractError(f"{filename} 必须是 JSON 对象。")
        return value

    manifest = read_object("manifest.json")
    validate_handoff_manifest(manifest)
    spec = validate_design_spec(read_object("spec.json"))
    ref = manifest["input_ref"]
    if manifest["files"].get("spec") != "spec.json" or any(
        ref.get(key) != spec["spec"][key] for key in ("spec_id", "spec_version", "content_hash")
    ):
        raise ContractError("交接清单与规格文件不一致。")
    plan = read_object("plan.json")
    if plan.get("plan_hash") != content_hash({key: value for key, value in plan.items()
                                             if key != "plan_hash"}):
        raise ContractError("交接计划的哈希校验失败。")
    execution = read_object("execution.json")
    tasks = execution.get("tasks")
    planned = plan.get("tasks")
    if (not isinstance(tasks, dict) or not isinstance(planned, list) or not planned
            or not all(isinstance(row, dict) and isinstance(row.get("id"), str) for row in planned)):
        raise ContractError("交接包缺少有效的任务记录。")
    planned_by_id = {row["id"]: row for row in planned}
    if len(planned_by_id) != len(planned) or set(planned_by_id) != set(tasks):
        raise ContractError("执行记录与交接计划的任务编号不一致。")
    requirements = {row["id"] for row in spec["requirements"]}
    covered = set()
    for row in planned:
        references = row.get("requirement_ids")
        if not isinstance(references, list) or not all(
            isinstance(ref, str) and ref in requirements for ref in references
        ):
            raise ContractError(f"{row['id']} 引用了规格中不存在的需求。")
        covered.update(references)
    if covered != requirements:
        raise ContractError("交接计划未覆盖全部规格需求。")

    artifact_count = 0
    for task_id, task in tasks.items():
        if not isinstance(task, dict) or not isinstance(task.get("artefacts"), list):
            raise ContractError(f"{task_id} 缺少有效的产物记录。")
        for artifact in task["artefacts"]:
            if not isinstance(artifact, dict) or not isinstance(artifact.get("path"), str):
                raise ContractError(f"{task_id} 缺少有效的产物路径。")
            name = artifact["path"]
            if not name.startswith("artifacts/"):
                raise ContractError(f"{task_id} 的产物不在 artifacts 目录中。")
            path = verified_artifact_path(directory, name)
            if hashlib.sha256(path.read_bytes()).hexdigest() != artifact.get("sha256"):
                raise ContractError(f"交接产物哈希校验失败：{name}")
            artifact_count += 1
        if manifest["handoff"]["ready"]:
            if task.get("status") != "done" or not task.get("accepted_by"):
                raise ContractError(f"交接包标记为就绪，但 {task_id} 缺少人工验收记录。")
            if planned_by_id[task_id].get("type") in {"code", "test", "doc"}:
                if not task["artefacts"] or not task.get("evidence"):
                    raise ContractError(f"{task_id} 缺少已验收的产物或证据。")
                verified_artifact_path(directory, task["evidence"])
    return {
        "project": manifest["project"],
        "ready_for_acceptance": manifest["handoff"]["ready"],
        "tasks": len(tasks),
        "verified_artifacts": artifact_count,
    }
