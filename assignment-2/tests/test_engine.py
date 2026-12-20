from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from orchestrator.engine import Orchestrator, TaskStatus
from orchestrator.executor import execute
from orchestrator.plan import PlanError, load_plan

ROOT = Path(__file__).resolve().parents[1]


def plan_path() -> Path:
    return ROOT / "task-plan-v0.1.yaml"


def make_engine(tmp_path: Path, *, recover_running: bool = False) -> Orchestrator:
    return Orchestrator(load_plan(plan_path()), tmp_path / "state.sqlite3", recover_running=recover_running)


def submit_evidence(engine: Orchestrator, task_id: str, tmp_path: Path, *, tamper: bool = False):
    """Create a minimal evidence file in the same layout as the executor."""
    task = next(item for item in engine.plan["tasks"] if item["id"] == task_id)
    record = engine.records[task_id]
    target = tmp_path / "state.sqlite3.artifacts" / task_id / f"attempt-{record.attempts}"
    target.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for relative in task["outputs"]:
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(f"content of {relative}\n", encoding="utf-8")
        import hashlib

        hashes[relative] = hashlib.sha256(destination.read_bytes()).hexdigest()
    if tamper:
        first = target / task["outputs"][0]
        first.write_text("tampered\n", encoding="utf-8")
    evidence = target / "evidence.json"
    evidence.write_text(
        json.dumps(
            {
                "task": task_id,
                "attempt": record.attempts,
                "files": list(task["outputs"]),
                "sha256": hashes,
                "checks": [],
                "behavior_verified": False,
            }
        ),
        encoding="utf-8",
    )
    engine.submit_result(task_id, str(evidence))
    return evidence


def test_dependency_must_finish_before_start(tmp_path):
    engine = make_engine(tmp_path)
    assert engine.records["T-001"].status == TaskStatus.READY
    with pytest.raises(PlanError, match="不可启动"):
        engine.start("T-002")
    engine.start("T-001")
    submit_evidence(engine, "T-001", tmp_path)
    engine.accept("T-001", "reviewer", "reviewed")
    assert engine.records["T-001"].status == TaskStatus.DONE
    assert engine.records["T-002"].status == TaskStatus.READY
    engine.start("T-002")


def test_accept_requires_existing_evidence_and_acceptance_note(tmp_path):
    engine = make_engine(tmp_path)
    engine.start("T-001")
    engine.submit_result("T-001", "arbitrary text")
    with pytest.raises(PlanError, match="验收说明"):
        engine.accept("T-001", "reviewer")
    with pytest.raises(PlanError, match="不存在"):
        engine.accept("T-001", "reviewer", "checked")


def test_accept_rejects_tampered_evidence(tmp_path):
    engine = make_engine(tmp_path)
    engine.start("T-001")
    submit_evidence(engine, "T-001", tmp_path, tamper=True)
    with pytest.raises(PlanError, match="产物已变更"):
        engine.accept("T-001", "reviewer", "checked")
    assert engine.records["T-001"].status == TaskStatus.AWAITING_ACCEPTANCE


def test_accept_accepts_valid_evidence(tmp_path):
    engine = make_engine(tmp_path)
    engine.start("T-001")
    submit_evidence(engine, "T-001", tmp_path)
    engine.accept("T-001", "reviewer", "checked all outputs")
    assert engine.records["T-001"].status == TaskStatus.DONE


def test_concurrent_start_only_one_wins(tmp_path):
    engine = make_engine(tmp_path)
    barrier = threading.Barrier(2)
    outcomes = []

    def worker():
        barrier.wait(timeout=5)
        try:
            engine.start("T-001")
        except PlanError:
            outcomes.append("rejected")
        else:
            outcomes.append("ok")

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker) for _ in range(2)]
        for future in futures:
            future.result(timeout=10)
    assert sorted(outcomes) == ["ok", "rejected"]
    record = engine.records["T-001"]
    assert record.status == TaskStatus.RUNNING
    assert record.attempts == 1
    assert record.history.count("started") == 1


def test_recover_running_after_restart(tmp_path):
    engine = make_engine(tmp_path)
    engine.start("T-001")
    restarted = Orchestrator(load_plan(plan_path()), tmp_path / "state.sqlite3", recover_running=True)
    record = restarted.records["T-001"]
    assert record.status == TaskStatus.FAILED
    assert "服务重启中断" in (record.result or "")
    restarted.retry("T-001")
    assert restarted.records["T-001"].status == TaskStatus.READY


def test_pause_during_running_then_resume(tmp_path):
    engine = make_engine(tmp_path)
    engine.start("T-001")
    engine.pause("T-001", "user request")
    assert engine.records["T-001"].status == TaskStatus.PAUSED
    with pytest.raises(PlanError, match="不在运行状态"):
        engine.submit_result("T-001", "late result")
    engine.resume("T-001", "reviewer")
    assert engine.records["T-001"].status == TaskStatus.READY


def test_local_template_evidence_has_hash_and_accepts(tmp_path):
    engine = make_engine(tmp_path)
    artifacts = tmp_path / "state.sqlite3.artifacts"
    task = next(item for item in load_plan(plan_path())["tasks"] if item["id"] == "T-001")
    evidence = execute(engine, task, artifacts)
    data = json.loads(evidence.read_text(encoding="utf-8"))
    assert data["sha256"]
    assert data["executor"] == "local-template"
    engine.accept("T-001", "reviewer", "template checked")
    assert engine.records["T-001"].status == TaskStatus.DONE


def test_assemble_custom_outputs(tmp_path):
    from orchestrator.assembly import assemble

    plan = load_plan(plan_path())
    plan["plan_id"] = "PLAN-TODO-001"
    plan["tasks"][0]["outputs"] = ["src/todo.py"]
    engine = Orchestrator(plan, tmp_path / "todo.sqlite")
    engine.start("T-001")
    evidence = submit_evidence(engine, "T-001", tmp_path)
    engine.accept("T-001", "reviewer", "checked")
    root = evidence.parents[2]
    assert (assemble(engine, root, project_name="todo") / "src/todo.py").is_file()
    (evidence.parent / "src/todo.py").write_bytes(b"changed")
    with pytest.raises(PlanError):
        assemble(engine, root)
