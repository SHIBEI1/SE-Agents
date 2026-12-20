"""Versioned JSON contracts for the homework 1 -> 2 -> 3 handoff.

The prototype keeps its internal SQLite state, but external handoffs are
plain UTF-8 JSON with stable field names.  This module is deliberately
dependency-free (standard library + PyYAML only indirectly) so the contract
can be checked from a clean environment.

Draft version: 0.1 (参见 contracts/*.schema.json、docs/接口契约-作业1到作业3-v0.1-draft.md)
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from integration.planning import DesignSpecification, validate_spec

from .engine import Orchestrator, TaskStatus

CONTRACT_VERSION = "0.1"
REFERENCE_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,39}$")
REQUIREMENT_ID = re.compile(r"^R-[0-9]{3}$")  # Legacy Markdown conventions.
MODULE_ID = re.compile(r"^MOD-[0-9]{2,3}$")
INTERFACE_ID = re.compile(r"^IF-[0-9]{3}$")
PRIORITIES = {"Must", "Should", "Could"}
PRIORITY_ALIASES = {
    "must": "Must",
    "必须": "Must",
    "should": "Should",
    "建议": "Should",
    "could": "Could",
    "可选": "Could",
}
OWNER_BY_TYPE = {
    "code": "Code-Agent",
    "test": "QA-Agent",
    "doc": "Doc-Agent",
    "research": "Research-Agent",
    "human": "Human",
}


class ContractError(ValueError):
    """A handoff document does not satisfy the draft contract."""


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def content_hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ContractError(message)


def validate_design_spec(data: Any) -> dict[str, Any]:
    """Validate a homework-1 design specification and return a normalized copy."""
    _require(isinstance(data, dict), "design_spec 根节点必须是 JSON 对象")
    _require(data.get("schema_version") == CONTRACT_VERSION, "schema_version 必须为 0.1")
    project = data.get("project")
    _require(isinstance(project, dict), "缺少 project")
    _require(
        isinstance(project.get("project_id"), str) and project["project_id"].strip(),
        "project.project_id 不能为空",
    )
    _require(
        isinstance(project.get("project_name"), str) and project["project_name"].strip(),
        "project.project_name 不能为空",
    )
    spec = data.get("spec")
    _require(isinstance(spec, dict), "缺少 spec")
    _require(isinstance(spec.get("spec_id"), str) and spec["spec_id"].strip(), "spec.spec_id 不能为空")
    _require(
        isinstance(spec.get("spec_version"), int) and spec["spec_version"] >= 1,
        "spec.spec_version 必须是 >=1 的整数",
    )
    _require(isinstance(spec.get("title"), str) and spec["title"].strip(), "spec.title 不能为空")

    requirements = data.get("requirements")
    _require(isinstance(requirements, list) and requirements, "requirements 必须是非空数组")
    seen: set[str] = set()
    normalized_requirements = []
    for index, item in enumerate(requirements):
        _require(isinstance(item, dict), f"requirements[{index}] 必须是对象")
        req_id = item.get("id")
        _require(isinstance(req_id, str) and REFERENCE_ID.fullmatch(req_id), f"需求编号格式错误：{req_id!r}")
        _require(req_id not in seen, f"需求编号重复：{req_id}")
        seen.add(req_id)
        priority = item.get("priority")
        _require(isinstance(priority, str) and priority in PRIORITIES, f"{req_id} 的 priority 必须是 Must/Should/Could")
        for field in ("description", "acceptance"):
            _require(
                isinstance(item.get(field), str) and item[field].strip(),
                f"{req_id} 的 {field} 不能为空",
            )
        normalized_requirements.append(dict(item))

    constraints = data.get("constraints")
    _require(isinstance(constraints, list), "constraints 必须是数组")
    _require(
        all(isinstance(item, str) and item.strip() for item in constraints),
        "constraints 的每一项都必须是非空字符串",
    )
    modules = data.get("modules", [])
    _require(isinstance(modules, list), "modules 必须是数组")
    module_ids = set()
    for module in modules:
        _require(isinstance(module, dict), "modules 的每一项必须是对象")
        _require(isinstance(module.get("id"), str) and REFERENCE_ID.fullmatch(module["id"]), "模块编号格式错误")
        _require(module["id"] not in module_ids, f"模块编号重复：{module['id']}")
        module_ids.add(module["id"])
        _require(isinstance(module.get("requirement_ids"), list) and module["requirement_ids"], f"{module['id']} 缺少需求引用")
        _require(
            all(isinstance(req, str) and req in seen for req in module["requirement_ids"]),
            f"{module['id']} 引用了不存在的需求",
        )
    interfaces = data.get("interfaces", [])
    _require(isinstance(interfaces, list), "interfaces 必须是数组")
    interface_ids = set()
    for interface in interfaces:
        _require(isinstance(interface, dict), "interfaces 的每一项必须是对象")
        _require(
            isinstance(interface.get("id"), str) and REFERENCE_ID.fullmatch(interface["id"]),
            "接口编号格式错误",
        )
        _require(interface["id"] not in interface_ids, f"接口编号重复：{interface['id']}")
        interface_ids.add(interface["id"])
        consumer, provider = interface.get("consumer"), interface.get("provider")
        _require(isinstance(consumer, str) and consumer in module_ids, f"{interface['id']} 的 consumer 不是有效模块")
        _require("provider" in interface and (provider is None or isinstance(provider, str)
                                             and provider in module_ids),
                 f"{interface['id']} 的 provider 不是有效模块或外部端点")
        _require(isinstance(interface.get("contract"), str) and interface["contract"].strip(), f"{interface['id']} 缺少契约描述")

    normalized = dict(data)
    normalized["requirements"] = normalized_requirements
    normalized.setdefault("constraints", constraints)
    normalized.setdefault("modules", modules)
    normalized.setdefault("interfaces", interfaces)
    normalized["spec"] = {key: value for key, value in spec.items() if key != "content_hash"}
    normalized["spec"]["content_hash"] = content_hash(
        {key: value for key, value in normalized.items() if key != "schema_version"}
    )
    return normalized


def parse_design_spec(data: str | bytes) -> dict[str, Any]:
    try:
        if isinstance(data, bytes):
            data = data.decode("utf-8-sig")
        value = json.loads(data.lstrip("\ufeff"))
        if isinstance(value, dict) and "schema_version" in value:
            return validate_design_spec(value)
        native = DesignSpecification.model_validate(value)
        validate_spec(native)
    except (UnicodeError, ValueError) as exc:
        raise ContractError(f"设计规格无效：{exc}") from exc
    fields = native.model_dump(mode="json")
    identity = content_hash(fields).split(":")[1][:16]
    project_id = f"project-{identity}"
    extensions = {"overview": native.overview}
    for key in ("flows", "entities"):
        if key in fields:
            extensions[key] = fields[key]
    if native.decision_context:
        extensions["decision_context"] = fields["decision_context"]
    return validate_design_spec({
        "schema_version": CONTRACT_VERSION,
        "project": {"project_id": project_id, "project_name": native.title},
        "spec": {"spec_id": f"DS-{identity}", "spec_version": 1, "title": native.title},
        "requirements": fields["requirements"],
        "modules": fields["modules"],
        "interfaces": [
            {"id": item.id, "name": item.name, "consumer": item.source_module,
             "provider": item.target_module, "contract": item.contract}
            for item in native.interfaces
        ],
        "constraints": fields["constraints"],
        "assumptions": fields["assumptions"],
        "extensions": extensions,
    })


def _priority(text: str) -> str:
    value = text.strip().strip("*` ")
    if value in PRIORITIES:
        return value
    return PRIORITY_ALIASES.get(value.casefold(), PRIORITY_ALIASES.get(value, "Must"))


def design_spec_from_markdown(
    markdown: str,
    *,
    project_id: str,
    project_name: str,
    spec_id: str,
    spec_version: int = 1,
) -> dict[str, Any]:
    """Best-effort adapter for a Markdown design spec.

    It only accepts requirements that have an observable acceptance column or
    an explicit ``验收：`` fragment.  Missing acceptance is an error rather
    than inventing one, so the fallback cannot silently weaken the contract.
    """
    title = next(
        (line.lstrip("# ").strip() for line in markdown.splitlines() if line.strip().startswith("#")),
        project_name,
    )
    requirements: list[dict[str, str]] = []
    seen: set[str] = set()
    for line in markdown.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or stripped.startswith("|---"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 2 or not REQUIREMENT_ID.fullmatch(cells[0]):
            continue
        req_id = cells[0]
        description = cells[1]
        priority = next((_priority(cell) for cell in cells[2:] if cell in PRIORITIES or cell in PRIORITY_ALIASES), "Must")
        acceptance_cells = [cell for cell in cells[2:] if cell and cell not in PRIORITIES and cell not in PRIORITY_ALIASES]
        acceptance = acceptance_cells[-1] if acceptance_cells else ""
        if not acceptance:
            raise ContractError(f"{req_id} 缺少可检查的验收条件；Markdown 输入必须包含验收列或“验收：”说明")
        if req_id in seen:
            raise ContractError(f"需求编号重复：{req_id}")
        seen.add(req_id)
        requirements.append(
            {
                "id": req_id,
                "priority": priority,
                "description": description,
                "acceptance": acceptance,
                "source": "hw1 markdown adapter",
            }
        )
    if not requirements:
        # Fallback for bullet-form specs: - R-001 ... （验收：...）
        for line in markdown.splitlines():
            match = re.match(r"^\s*[-*]\s*(R-[0-9]{3})\s*[：:、.\- ]?\s*(.+)$", line)
            if not match:
                continue
            req_id, body = match.group(1), match.group(2).strip()
            acceptance_match = re.search(r"验收[：:]\s*(.+)$", body)
            if not acceptance_match:
                raise ContractError(f"{req_id} 缺少验收条件；请补充“验收：……”或改用标准 JSON")
            acceptance = acceptance_match.group(1).strip()
            description = body[: acceptance_match.start()].rstrip("；;，, ")
            if req_id in seen:
                raise ContractError(f"需求编号重复：{req_id}")
            seen.add(req_id)
            requirements.append(
                {
                    "id": req_id,
                    "priority": "Must",
                    "description": description or body,
                    "acceptance": acceptance,
                    "source": "hw1 markdown adapter",
                }
            )
    if not requirements:
        raise ContractError("Markdown 中没有识别到 R-xxx 需求；需要表格或列表形式的稳定编号")
    constraints = []
    current = ""
    for line in markdown.splitlines():
        if line.strip().startswith("#"):
            current = line
            continue
        if "约束" in current or "非功能" in current:
            stripped = line.strip()
            if stripped.startswith(("-", "*")):
                constraints.append(stripped.lstrip("-* ").strip())
    if not constraints:
        raise ContractError("Markdown 中没有识别到约束条件；请在“约束/非功能”章节补充")
    return validate_design_spec(
        {
            "schema_version": CONTRACT_VERSION,
            "project": {"project_id": project_id, "project_name": project_name},
            "spec": {"spec_id": spec_id, "spec_version": spec_version, "title": title},
            "requirements": requirements,
            "constraints": constraints,
            "modules": [],
            "interfaces": [],
            "assumptions": [],
        }
    )


def load_design_spec(path: str | Path, *, project_id: str | None = None, project_name: str | None = None, spec_id: str | None = None) -> dict[str, Any]:
    source = Path(path)
    if not source.is_file():
        raise ContractError(f"找不到设计规格文件：{source}")
    if source.suffix.lower() == ".json":
        return parse_design_spec(source.read_bytes())
    markdown = source.read_text(encoding="utf-8-sig")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", source.stem).strip("-") or "project"
    return design_spec_from_markdown(
        markdown,
        project_id=project_id or stem,
        project_name=project_name or source.stem,
        spec_id=spec_id or f"DS-{stem[:60]}",
    )


def plan_contract(plan: dict[str, Any]) -> dict[str, Any]:
    tasks = []
    for task in plan["tasks"]:
        task_type = task["type"]
        tasks.append(
            {
                "id": task["id"],
                "name": task["name"],
                "type": task_type,
                "owner": task.get("owner") or OWNER_BY_TYPE.get(task_type, "Human"),
                "priority": task.get("priority", "Must"),
                "module_ids": task.get("module_ids", []),
                "requirement_ids": list(task["requirements"]),
                "depends_on": list(task["depends_on"]),
                "inputs": task.get("inputs", []),
                "expected_artefacts": list(task.get("outputs", [])),
                "done_criteria": list(task.get("acceptance", [])) + [
                    f"{ref} {text}" for ref, text in task.get("test_requirements", {}).items()
                ],
                "verification": task.get(
                    "verification",
                    {
                        "method": "test_and_human",
                        "check_id": f"CHECK-{task['id']}",
                        "verifier": "QA-Agent",
                        "requires_human": True,
                    },
                ),
                "estimate_days": task.get("estimate_days", 0.5),
                "task_version": task.get("task_version", 1),
            }
        )
    body = {
        "plan_id": plan.get("plan_id", "PLAN-UNSPECIFIED"),
        "plan_version": plan.get("plan_version", 1),
        "tasks": tasks,
    }
    return {**body, "plan_hash": content_hash(body)}


def _accepted_record(events: list[dict[str, Any]], task_id: str) -> tuple[str | None, str | None]:
    for event in reversed(events):
        if event["task_id"] == task_id and event["event"] == "accepted":
            detail = event.get("detail") or ""
            reviewer = detail.split(":", 1)[0].strip() or None
            return reviewer, event.get("created_at")
    return None, None


def build_handoff(
    engine: Orchestrator,
    plan: dict[str, Any],
    spec: dict[str, Any],
    output_dir: str | Path,
) -> Path:
    """Write manifest/spec/plan/execution and copy available artifacts."""
    spec = validate_design_spec(spec)
    _require(set(plan["requirement_ids"]) == {row["id"] for row in spec["requirements"]},
             "计划需求编号与交接规格不一致")
    out = Path(output_dir)
    artifacts_dir = out / "artifacts"
    reports_dir = out / "reports"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    records = engine.records
    events = engine.events()

    plan_doc = plan_contract(plan)
    (out / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "plan.json").write_text(json.dumps(plan_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    execution_tasks: dict[str, Any] = {}
    for task in plan["tasks"]:
        task_id = task["id"]
        _require(bool(REFERENCE_ID.fullmatch(task_id)), "交接包任务编号不符合规格")
        record = records[task_id]
        artefacts = []
        evidence_source = Path(record.result) if record.result else None
        if evidence_source and evidence_source.is_file():
            try:
                evidence = json.loads(evidence_source.read_text(encoding="utf-8-sig"))
            except json.JSONDecodeError:
                evidence = {}
            attempt = int(evidence.get("attempt", record.attempts) or record.attempts)
            target = artifacts_dir / task_id / f"attempt-{attempt}"
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(evidence_source, target / "evidence.json")
            for relative in evidence.get("files", []):
                _require(relative in task["outputs"], f"{task_id} 包含未列入计划的产物")
                source = verified_artifact_path(evidence_source.parent, relative)
                contents = source.read_bytes()
                digest = hashlib.sha256(contents).hexdigest()
                recorded = evidence.get("sha256", {}).get(relative)
                _require(record.status != TaskStatus.DONE or recorded == digest,
                         f"{task_id} 的已验收产物校验失败：{relative}")
                destination = target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(contents)
                artefacts.append({
                    "path": destination.relative_to(out).as_posix(),
                    "sha256": digest,
                    "kind": "code" if relative.endswith((".py", ".js", ".html", ".css")) else "doc",
                })
        reviewer, accepted_at = _accepted_record(events, task_id)
        execution_tasks[task_id] = {
            "status": record.status.value,
            "attempts": record.attempts,
            "artefacts": artefacts,
            "evidence": (target / "evidence.json").relative_to(out).as_posix()
            if artefacts
            else None,
            "accepted_by": reviewer,
            "accepted_at": accepted_at,
            "failure_reason": record.result if record.status in {TaskStatus.FAILED, TaskStatus.PAUSED} else None,
        }

    done = all(record.status == TaskStatus.DONE for record in records.values())
    if done:
        run_status = "completed"
    elif any(record.status == TaskStatus.RUNNING for record in records.values()):
        run_status = "running"
    elif all(record.status == TaskStatus.BLOCKED for record in records.values()):
        run_status = "not_started"
    else:
        run_status = "partial"
    execution = {
        "run_id": plan.get("plan_id", "RUN-UNSPECIFIED"),
        "run_status": run_status,
        "tasks": execution_tasks,
        "events": [
            {
                "sequence": index + 1,
                "task_id": event["task_id"],
                "action": event["event"],
                "reason": event.get("detail"),
                "timestamp": event.get("created_at"),
            }
            for index, event in enumerate(events)
        ],
        "blockages": [],
        "change_requests": [],
    }
    (out / "execution.json").write_text(
        json.dumps(execution, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    manifest = {
        "schema_version": CONTRACT_VERSION,
        "artifact_type": "orchestration_handoff",
        "produced_by": "homework2",
        "produced_at": datetime.now(timezone.utc).isoformat(),
        "project": {
            "project_id": spec["project"]["project_id"],
            "project_name": spec["project"]["project_name"],
        },
        "input_ref": {
            "spec_id": spec["spec"]["spec_id"],
            "spec_version": spec["spec"]["spec_version"],
            "content_hash": spec["spec"]["content_hash"],
        },
        "files": {
            "spec": "spec.json",
            "plan": "plan.json",
            "execution": "execution.json",
            "artifacts_dir": "artifacts",
            "reports_dir": "reports",
        },
        "handoff": {
            "target": "homework3",
            "ready": done,
            "notes": "全部任务已验收" if done else "任务尚未全部验收；ready=false",
        },
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    validate_handoff_manifest(manifest)
    (reports_dir / "summary.md").write_text(
        f"# 交接摘要\n\n- project: {spec['project']['project_name']}\n"
        f"- plan: {plan_doc['plan_id']}\n- run_status: {run_status}\n"
        f"- ready: {done}\n",
        encoding="utf-8",
    )
    return out


def validate_handoff_manifest(data: Any) -> None:
    _require(isinstance(data, dict), "manifest 根节点必须是对象")
    _require(data.get("schema_version") == CONTRACT_VERSION, "manifest schema_version 必须为 0.1")
    _require(data.get("artifact_type") == "orchestration_handoff", "manifest artifact_type 不正确")
    _require(data.get("produced_by") == "homework2", "manifest produced_by 不正确")
    for key in ("project", "input_ref", "files", "handoff"):
        _require(isinstance(data.get(key), dict), f"manifest 缺少 {key}")
    _require(data["files"].get("plan") == "plan.json", "manifest files.plan 必须指向 plan.json")
    _require(data["files"].get("execution") == "execution.json", "manifest files.execution 必须指向 execution.json")
    _require(data["handoff"].get("target") == "homework3", "manifest target 必须是 homework3")
    _require(type(data["handoff"].get("ready")) is bool, "manifest handoff.ready 必须为布尔值")


def verified_artifact_path(root: Path, manifest_path: str) -> Path:
    """Resolve an artifact path from the package without escaping the package."""
    _require(isinstance(manifest_path, str) and bool(manifest_path.strip())
             and "\\" not in manifest_path and ":" not in manifest_path,
             f"交接包中的产物路径无效：{manifest_path}")
    relative = PurePosixPath(manifest_path)
    path = (root / relative).resolve()
    if (relative.is_absolute() or ".." in relative.parts
            or not path.is_relative_to(root.resolve()) or not path.is_file()):
        raise ContractError(f"交接包中的产物路径无效：{manifest_path}")
    return path
