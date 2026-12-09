from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from assignment3.handoff import inspect_handoff
from orchestrator.contracts import (
    ContractError,
    build_handoff,
    load_design_spec,
    parse_design_spec,
    plan_contract,
    validate_design_spec,
    validate_handoff_manifest,
)
from orchestrator.engine import Orchestrator
from orchestrator.plan import load_plan

from integration.planning import DesignSpecification

ROOT = Path(__file__).resolve().parents[1]


def sample_spec() -> dict:
    return {
        "schema_version": "0.1",
        "project": {"project_id": "todo-demo", "project_name": "待办事项网页"},
        "spec": {"spec_id": "DS-TODO-001", "spec_version": 1, "title": "待办事项网页 · 设计规格"},
        "requirements": [
            {
                "id": f"R-{index:03d}",
                "priority": "Must",
                "description": f"功能 {index}",
                "acceptance": f"按步骤检查功能 {index}",
            }
            for index in range(1, 8)
        ],
        "constraints": ["使用原生 HTML/CSS/JavaScript，Python 标准库启动"],
    }


def test_valid_design_spec_gets_content_hash():
    spec = validate_design_spec(sample_spec())
    assert spec["spec"]["content_hash"].startswith("sha256:")
    assert validate_design_spec(spec) == spec


def test_workspace_design_round_trips_into_the_handoff_contract():
    native = DesignSpecification.model_validate({
        "title": "设计规格",
        "overview": "描述系统",
        "requirements": [{"id": "REQ-A", "description": "保存设置", "priority": "Must",
                          "acceptance": "重开后设置仍存在"}],
        "modules": [{"id": "Settings", "name": "设置", "responsibility": "保存",
                     "requirement_ids": ["REQ-A"]}],
        "interfaces": [{"id": "Save", "name": "写入", "source_module": "Settings",
                        "contract": "调用外部存储"}],
    })
    spec = parse_design_spec(native.model_dump_json())
    assert spec["requirements"][0]["id"] == "REQ-A"
    assert spec["interfaces"][0]["provider"] is None
    assert spec == parse_design_spec(json.dumps(spec))


def test_design_spec_rejects_missing_acceptance_and_duplicate_ids():
    spec = sample_spec()
    spec["requirements"][0].pop("acceptance")
    with pytest.raises(ContractError, match="acceptance"):
        validate_design_spec(spec)
    spec = sample_spec()
    spec["requirements"][1]["id"] = "R-001"
    with pytest.raises(ContractError, match="重复"):
        validate_design_spec(spec)


def test_markdown_adapter_reads_bookstore_table():
    spec = load_design_spec(
        ROOT / "specs" / "online-bookstore-srs-v0.1.md",
        project_id="online-bookstore",
        project_name="在线书店",
        spec_id="DS-BOOKSTORE-001",
    )
    assert len(spec["requirements"]) == 11
    assert spec["requirements"][0]["id"] == "R-001"
    assert spec["requirements"][0]["priority"] == "Must"
    assert spec["requirements"][0]["acceptance"]
    assert spec["constraints"]


def test_markdown_adapter_does_not_invent_acceptance():
    with pytest.raises(ContractError):
        load_design_spec(
            ROOT / "specs" / "todo-example.md",
            project_id="todo",
            project_name="待办事项",
            spec_id="DS-TODO",
        )


def test_plan_contract_adds_owner_and_artifact_names():
    plan = load_plan(Path(__file__).with_name("fixtures") / "todo-plan.json")
    contract = plan_contract(plan)
    assert contract["plan_hash"].startswith("sha256:")
    assert contract["tasks"][0]["owner"] == "Code-Agent"
    assert contract["tasks"][0]["expected_artefacts"] == ["index.html"]
    assert contract["tasks"][0]["verification"]["requires_human"] is True


def test_build_handoff_writes_manifest_and_validates(tmp_path):
    plan = load_plan(Path(__file__).with_name("fixtures") / "todo-plan.json")
    engine = Orchestrator(plan, tmp_path / "state.sqlite3")
    package = build_handoff(engine, plan, sample_spec(), tmp_path / "handoff")
    manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
    validate_handoff_manifest(manifest)
    assert manifest["artifact_type"] == "orchestration_handoff"
    assert manifest["handoff"]["ready"] is False
    assert (package / "spec.json").exists()
    assert (package / "plan.json").exists()
    assert (package / "execution.json").exists()
    assert manifest["input_ref"]["content_hash"].startswith("sha256:")
    assert inspect_handoff(package)["ready_for_acceptance"] is False
    manifest["handoff"]["ready"] = True
    (package / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ContractError, match="缺少人工验收"):
        inspect_handoff(package)


def test_accepted_delivery_reaches_homework_three_with_verified_artifacts(tmp_path):
    plan = load_plan(Path(__file__).with_name("fixtures") / "todo-plan.json")
    engine = Orchestrator(plan, tmp_path / "state.sqlite3")
    engine.start("T-001")
    output = b"<html></html>"
    (tmp_path / "index.html").write_bytes(output)
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({
        "task": "T-001", "attempt": 1, "files": ["index.html"],
        "sha256": {"index.html": hashlib.sha256(output).hexdigest()},
    }), encoding="utf-8")
    engine.submit_result("T-001", str(evidence))
    engine.accept("T-001", "reviewer", "页面已核对")
    package = build_handoff(engine, plan, sample_spec(), tmp_path / "handoff")
    summary = inspect_handoff(package)
    assert summary["ready_for_acceptance"] is True
    assert summary["verified_artifacts"] == 1
    artifact, = package.glob("artifacts/*/*/index.html")
    artifact.write_bytes(b"modified")
    with pytest.raises(ContractError, match="哈希校验失败"):
        inspect_handoff(package)
