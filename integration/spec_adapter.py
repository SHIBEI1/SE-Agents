"""Validate and translate homework contracts without mutating the blackboard."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator
from orchestrator.contracts import (
    CONTRACT_VERSION,
    ContractError,
    plan_contract,
    validate_design_spec,
    validate_handoff_manifest,
)

from integration.planning import (
    DesignSpecification,
    Engineering,
    fingerprint,
    validate_plan,
    validate_spec,
)
from integration.secret_guard import redact_secrets

EXTRA = ("overview", "scope_hash", "entities", "flows", "decision_context")
MARKER = "\n```se-agents-design-v0.1\n"


@lru_cache(maxsize=2)
def _schema(name):
    root = Path(__file__).resolve().parent
    folder = root.parent / "assignment-2" / "contracts"
    if not folder.is_dir():
        folder = root / "contracts"
    return Draft202012Validator(json.loads((folder / f"{name}.schema.json").read_text("utf8")))


def _check(name, value):
    error = next(_schema(name).iter_errors(value), None)
    if error:
        raise ContractError(
            redact_secrets(f"{error.json_path} 不符合 {name} v0.1 规范（{error.validator}）")
        )


def _safe(value):
    return json.loads(redact_secrets(json.dumps(value, ensure_ascii=False, allow_nan=False)))


def _normalized(payload):
    _check("design_spec", payload)
    normalized = validate_design_spec(payload)
    recorded = payload["spec"].get("content_hash")
    if recorded is not None and normalized["spec"]["content_hash"] != recorded:
        raise ContractError("规格 content_hash 校验失败，请核对文件内容和版本。")
    return normalized


def to_contract_v01(
    spec: DesignSpecification, *, project_id: str, spec_id: str, spec_version: int = 1
) -> dict:
    validate_spec(spec)
    data = spec.model_dump(mode="json")
    extra = {k: data[k] for k in EXTRA if k in data}
    gaps = {
        r["id"]: r.pop("verification_gaps")
        for r in data["requirements"]
        if r.get("verification_gaps")
    }
    if gaps:
        extra["verification_gaps"] = gaps
    interfaces = [
        dict(
            id=i.id,
            name=i.name,
            consumer=i.source_module,
            provider=i.target_module,
            contract=i.contract,
        )
        for i in spec.interfaces
    ]
    payload = dict(
        schema_version=CONTRACT_VERSION,
        project=dict(project_id=project_id, project_name=spec.title),
        spec=dict(spec_id=spec_id, spec_version=spec_version, title=spec.title),
        requirements=data["requirements"],
        modules=data["modules"],
        interfaces=interfaces,
        constraints=spec.constraints,
        assumptions=spec.assumptions,
        extensions=extra,
    )
    # Hash only the sanitized representation that will actually be distributed.
    return _normalized(_safe(payload))


def from_contract_v01(payload: dict) -> DesignSpecification:
    data = _normalized(payload)
    extra = data.get("extensions", {})
    native = {k: extra[k] for k in EXTRA if k in extra}
    title = data["spec"]["title"]
    native.setdefault("overview", title)
    gaps = extra.get("verification_gaps", {})
    if not isinstance(gaps, dict) or gaps.keys() - {r["id"] for r in data["requirements"]}:
        raise ContractError("验收缺口必须按现有需求编号登记。")
    requirements = [
        {
            **{k: v for k, v in r.items() if k != "source"},
            "verification_gaps": gaps.get(r["id"], []),
        }
        for r in data["requirements"]
    ]
    # v0.1 allows omitting modules. Present a single draft boundary for human confirmation.
    modules = data["modules"] or [
        dict(
            id="MOD-01",
            name=title,
            responsibility=native["overview"],
            requirement_ids=[r["id"] for r in requirements],
        )
    ]
    spec = DesignSpecification(
        **native,
        title=title,
        requirements=requirements,
        modules=modules,
        interfaces=[
            dict(
                id=i["id"],
                name=i["name"],
                source_module=i["consumer"],
                target_module=i["provider"],
                contract=i["contract"],
            )
            for i in data["interfaces"]
        ],
        constraints=data["constraints"],
        assumptions=data.get("assumptions", []),
    )
    validate_spec(spec)
    return spec


def _structured(text: str):
    text = text.replace("\r\n", "\n").lstrip("\ufeff").strip()
    if MARKER in text:
        text = text.rsplit(MARKER, 1)[1].removesuffix("```").strip()
        if not text.startswith("{"):
            raise ContractError("Markdown 中的标准规格数据不完整。")
    if not text.startswith(("{", "[")):
        return None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ContractError("JSON 设计规格无法解析。") from exc
    if not isinstance(data, dict):
        raise ContractError("设计规格须为 JSON 对象。")
    return data


def imported_design(text: str) -> DesignSpecification | None:
    data = _structured(text)
    if data is None:
        return None
    if "schema_version" in data:
        spec = from_contract_v01(data)
    else:
        spec = DesignSpecification.model_validate(data)
        validate_spec(spec)
    if spec.decision_context and spec.decision_context.execution_status == "conditional":
        raise ContractError("条件性设计规格仍有待验证条件，请先完成验证。")
    return spec


def design_contract(eng: Engineering, run_id: str) -> dict:
    if not eng.design or eng.design_approval != fingerprint(eng.design):
        raise ContractError("请先确认当前设计规格。")
    source = _structured(eng.source_text)
    if source and "schema_version" in source and from_contract_v01(source) == eng.design:
        # Preserve external IDs, provenance and vendor extensions when the design did not change.
        safe = _safe(source)
        if not safe.get("modules"):
            safe["modules"] = _safe(eng.design.model_dump(mode="json")["modules"])
        safe["spec"].pop("content_hash", None)
        return _normalized(safe)
    return to_contract_v01(
        eng.design, project_id=run_id, spec_id=f"DS-{fingerprint(eng.design)[:20]}"
    )


def _plan(eng, run_id):
    return plan_contract(
        _safe(
            dict(
                plan_id=f"PLAN-{run_id}",
                plan_version=eng.plan_revisions + 1,
                tasks=[
                    dict(
                        id=t.id,
                        name=t.title,
                        type=t.kind,
                        owner=t.owner,
                        priority=t.priority,
                        module_ids=t.module_ids,
                        requirements=t.requirement_ids,
                        depends_on=t.depends_on,
                        outputs=t.deliverables,
                        acceptance=t.done_criteria,
                        estimate_days=t.estimate_hours / 8,
                    )
                    for t in eng.plan.tasks
                ],
            )
        )
    )


def _artifacts(files, task, progress):
    from assignment3.project import check_path

    if not progress or not progress.output:
        return [], None
    items = []
    prefix = f"artifacts/{task.id}/"
    for item in progress.output.files:
        check_path(item.path)
        path = prefix + item.path
        if path in files or item.path not in task.deliverables or redact_secrets(path) != path:
            raise ContractError("交付文件路径重复、含敏感信息或不在任务清单中。")
        raw = item.content.encode()
        if progress.sha256.get(item.path) != hashlib.sha256(raw).hexdigest():
            raise ContractError(f"{task.id} 的交付文件哈希与记录不一致。")
        files[path] = redact_secrets(item.content).encode()
        items.append(
            dict(path=path, sha256=hashlib.sha256(files[path]).hexdigest(), kind=task.kind)
        )
    evidence = f"reports/{task.id}.json"
    files[evidence] = _json(
        dict(
            task=task.id,
            evidence=progress.evidence,
            files=items,
            review_findings=progress.review_findings,
        )
    )
    return items, evidence


def _json(value):
    return redact_secrets(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)).encode()


def _execution(eng, run_id, files):
    tasks = {}
    ready = True
    latest = {e.task_id: e for e in eng.events}
    for task in eng.plan.tasks:
        progress = eng.tasks.get(task.id)
        items, evidence = _artifacts(files, task, progress)
        event = latest.get(task.id)
        accepted = (
            progress
            and progress.status == "done"
            and event
            and event.action == "accept"
            and event.actor == "human"
            and event.plan_hash == eng.plan_approval
        )
        if not accepted or (
            task.kind in {"code", "test", "doc"}
            and (not items or len(items) != len(task.deliverables) or not progress.evidence.strip())
        ):
            ready = False
        tasks[task.id] = dict(
            status=progress.status if progress else "pending",
            attempts=progress.attempts if progress else 0,
            artefacts=items,
            evidence=evidence,
            accepted_by=event.actor if accepted else None,
            accepted_at=event.timestamp if accepted else None,
            failure_reason=progress.reason if progress and progress.status == "failed" else None,
        )
    status = "completed" if all(t["status"] == "done" for t in tasks.values()) else "partial"
    return dict(
        run_id=run_id,
        run_status=status,
        tasks=tasks,
        events=[e.model_dump() for e in eng.events],
        blockages=[],
        change_requests=[],
    ), ready


def standalone_plan(spec: dict, plan: dict) -> dict:
    """Convert the portable plan back to the independent orchestrator input."""
    from orchestrator.plan import validate_plan as validate_standalone

    result = {
        "specification": json.dumps(spec, ensure_ascii=False),
        "requirement_ids": [item["id"] for item in spec["requirements"]],
        "tasks": [
            {**task, "requirements": task["requirement_ids"],
             "outputs": task["expected_artefacts"], "acceptance": task["done_criteria"]}
            for task in plan["tasks"]
        ],
    }
    validate_standalone(result)
    return result


def handoff_zip(eng: Engineering, run_id: str) -> bytes:
    spec = design_contract(eng, run_id)
    if not eng.plan or eng.plan_approval != fingerprint(eng.plan):
        raise ContractError("请先确认当前任务计划。")
    validate_plan(eng.plan, eng.design)
    plan = _plan(eng, run_id)
    covered = {ref for task in plan["tasks"] for ref in task["requirement_ids"]}
    if covered != {r["id"] for r in spec["requirements"]}:
        raise ContractError("标准交接需要任务覆盖全部需求，请核对尚未排期的需求。")
    files = {"artifacts/": b"", "reports/": b""}
    execution, ready = _execution(eng, run_id, files)
    manifest = dict(
        schema_version=CONTRACT_VERSION,
        artifact_type="orchestration_handoff",
        produced_by="homework2",
        produced_at=datetime.now(timezone.utc).isoformat(),
        project=spec["project"],
        input_ref={k: spec["spec"][k] for k in ("spec_id", "spec_version", "content_hash")},
        files=dict(
            spec="spec.json",
            plan="plan.json",
            execution="execution.json",
            artifacts_dir="artifacts",
            reports_dir="reports",
        ),
        handoff=dict(
            target="homework3",
            ready=ready,
            notes="已完成人工验收" if ready else "尚未完成全部任务的人工验收与证据核对",
        ),
    )
    _check("orchestration_handoff", manifest)
    validate_handoff_manifest(manifest)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in (
            ("manifest", manifest),
            ("spec", spec),
            ("plan", plan),
            ("execution", execution),
        ):
            archive.writestr(name + ".json", _json(data))
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()
