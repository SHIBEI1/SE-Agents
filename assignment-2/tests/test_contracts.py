from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestrator.contracts import (
    ContractError,
    build_handoff,
    load_design_spec,
    plan_contract,
    validate_design_spec,
    validate_handoff_manifest,
)
from orchestrator.engine import Orchestrator
from orchestrator.plan import load_plan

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
    plan = load_plan(ROOT / "data" / "todo-plan.json")
    contract = plan_contract(plan)
    assert contract["plan_hash"].startswith("sha256:")
    assert contract["tasks"][0]["owner"] == "Code-Agent"
    assert contract["tasks"][0]["expected_artefacts"] == ["index.html"]
    assert contract["tasks"][0]["verification"]["requires_human"] is True


def test_build_handoff_writes_manifest_and_validates(tmp_path):
    plan = load_plan(ROOT / "data" / "todo-plan.json")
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
