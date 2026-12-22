import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from assignment3.handoff import inspect_handoff
from jsonschema import Draft202012Validator
from orchestrator.contracts import load_design_spec

from integration.benchmark_fixtures import spec_reply
from integration.planning import (
    DesignSpecification,
    Engineering,
    TaskEvent,
    TaskOutput,
    fingerprint,
)
from integration.schemas import DesignReference, RunConfig
from integration.secret_guard import MASK
from integration.service import Service
from integration.spec_adapter import (
    MARKER,
    design_contract,
    from_contract_v01,
    handoff_zip,
    imported_design,
    to_contract_v01,
)
from scripts.run_benchmark_suite import answer, configuration, ideas


def design():
    spec = DesignSpecification.model_validate(spec_reply("requirements_spec", {}))
    spec.requirements[0].verification_gaps = ["核对并发结果"]
    spec.interfaces[0].target_module = None
    spec.scope_hash = "scope-1"
    return spec


def contract():
    return to_contract_v01(design(), project_id="campus", spec_id="DS-01", spec_version=3)


def validate(name, payload):
    path = Path(__file__).parents[1] / "assignment-2" / "contracts" / (name + ".schema.json")
    Draft202012Validator(json.loads(path.read_text("utf8"))).validate(payload)


def test_contract_roundtrip_import_and_markdown(tmp_path):
    payload = contract()
    validate("design_spec", payload)
    assert payload["interfaces"][0]["provider"] is None
    assert payload["interfaces"][0]["consumer"] == "M01"
    assert payload["spec"]["content_hash"].startswith("sha256:")
    path = tmp_path / "design-spec.json"
    text = json.dumps(payload, ensure_ascii=False)
    path.write_text(text, "utf8")
    assert load_design_spec(path) == payload
    assert from_contract_v01(payload) == design()
    assert imported_design("# 规格\n" + MARKER + text + "\n```") == design()
    assert imported_design(design().model_dump_json()) == design()
    assert imported_design("# 自由文本") is None

    # The exchange format permits omitting module boundaries. Keep the source identity
    # when the user confirms the single suggested module in the workbench.
    for key in ("modules", "interfaces", "extensions"):
        payload.pop(key)
    del payload["spec"]["content_hash"]
    source = ("# 设计\n" + MARKER + json.dumps(payload) + "\n```").replace("\n", "\r\n")
    draft = imported_design(source)
    assert len(draft.modules) == 1
    eng = Engineering(design=draft, source_text=source, design_approval=fingerprint(draft))
    confirmed = design_contract(eng, "new-run")
    assert confirmed["spec"]["spec_id"] == "DS-01"
    assert from_contract_v01(confirmed) == draft


def test_strict_schema_hash_and_semantics():
    payload = contract()
    payload["requirements"][0]["description"] = "未签署的改动"
    with pytest.raises(ValueError, match="content_hash"):
        from_contract_v01(payload)
    payload = contract()
    del payload["spec"]["content_hash"]
    with pytest.raises(ValueError):
        from_contract_v01({**payload, "unexpected": True})
    payload["modules"][0]["requirement_ids"] = ["missing"]
    with pytest.raises(ValueError, match="不存在"):
        from_contract_v01(payload)
    with pytest.raises(ValueError):
        to_contract_v01(design(), project_id="bad/id", spec_id="bad")


def test_assignment_one_stops_at_signed_design(tmp_path):
    service = Service(tmp_path)
    config = configuration("auto", False).model_copy(update={"stop_after_design": True})
    run = service.create(next(iter(ideas().values())), config)
    row = service.execute(run)
    gates = []
    for _ in range(15):
        request = service.request(run)
        if not request:
            break
        gates.append(request["kind"])
        row = service.execute(run, answer(request, False), demo=True)
    assert gates[-1] == "design_confirm" and row["status"] == "completed"
    eng = service.store.board(run).engineering
    assert eng.plan is None and eng.design_approval == fingerprint(eng.design)
    assert not any(c["task"].startswith("task_decompose:") for c in service.store.call_log(run))
    assert from_contract_v01(design_contract(eng, run)) == eng.design


def imported_plan(tmp_path):
    service = Service(tmp_path)
    ref = DesignReference(name="spec.json", text=json.dumps(contract(), ensure_ascii=False))
    run = service.create("", RunConfig(workflow_mode="planning"), design_reference=ref)
    service.execute(run)
    assert not service.store.call_log(run)
    for gate in ("design_confirm", "plan_confirm"):
        request = service.request(run)
        assert request["kind"] == gate
        row = service.execute(run, answer(request, False), demo=True)
    assert row["status"] == "completed"
    eng = service.store.board(run).engineering
    assert eng.design == design() and eng.plan
    return run, eng


def unpack(package, folder):
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        z.extractall(folder)
        validate("orchestration_handoff", json.loads(z.read("manifest.json")))
        assert json.loads(z.read("spec.json"))["spec"]["spec_id"] == "DS-01"
    return inspect_handoff(folder)


def test_import_to_pm_and_verified_zip(tmp_path, monkeypatch):
    run, eng = imported_plan(tmp_path)
    assert not unpack(handoff_zip(eng, run), tmp_path / "pending")["ready_for_acceptance"]
    secret = "test-export-secret-321"
    monkeypatch.setenv("HANDOFF_API_KEY", secret)
    for task in eng.plan.tasks:
        progress = eng.tasks[task.id]
        progress.status = "done"
        progress.evidence = "已逐项核对 " + secret
        progress.output = TaskOutput(
            summary="已交付",
            files=[dict(path=f, content=secret) for f in task.deliverables],
            evidence=["核对完成"],
        )
        progress.sha256 = {
            f: hashlib.sha256(secret.encode()).hexdigest() for f in task.deliverables
        }
        eng.events.append(
            TaskEvent(
                sequence=len(eng.events) + 1,
                task_id=task.id,
                action="accept",
                from_status="review",
                to_status="done",
                actor="human",
                reason="通过",
                timestamp=42,
                plan_hash=eng.plan_approval,
            )
        )
    package = handoff_zip(eng, run)
    result = unpack(package, tmp_path / "accepted")
    assert result["ready_for_acceptance"] and result["verified_artifacts"] == len(eng.plan.tasks)
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        text = b"".join(z.read(n) for n in z.namelist()).decode()
        assert secret not in text and MASK in text
    eng.tasks[eng.plan.tasks[0].id].output.files[0].content = "changed"
    with pytest.raises(ValueError, match="哈希"):
        handoff_zip(eng, run)


def test_tampered_upload_not_saved(tmp_path):
    service = Service(tmp_path)
    data = contract()
    data["spec"]["title"] = "错误版本"
    with pytest.raises(ValueError, match="content_hash"):
        service.create(json.dumps(data), RunConfig(workflow_mode="planning"))
    assert not service.store.list_runs()
