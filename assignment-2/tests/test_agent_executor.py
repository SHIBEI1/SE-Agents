from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import orchestrator.agent as agent
import orchestrator.agent_executor as agent_executor
import pytest
from orchestrator.agent import ModelRequestError
from orchestrator.engine import Orchestrator, TaskStatus
from orchestrator.plan import PlanError, load_plan

ROOT = Path(__file__).resolve().parents[1]


def test_model_adapter_uses_workspace_compatible_endpoint(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MODEL_API_KEY", "test-credential")
    monkeypatch.setenv("MODEL_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("MODEL_NAME", "test-model")
    options = {}

    def complete(**kwargs):
        options.update(kwargs)
        return SimpleNamespace(choices=[
            SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='{"ok":true}'))
        ])

    class Client:
        def __init__(self, **kwargs):
            options.update(kwargs)
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=complete))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

    monkeypatch.setattr(agent, "OpenAI", Client)
    assert agent.request_json("test") == {"ok": True}
    assert options["base_url"] == "https://example.invalid/v1"
    assert options["model"] == "test-model"
    assert options["response_format"] == {"type": "json_object"}
    assert options["max_tokens"] == 8192


def test_model_adapter_retries_rate_limit_and_json_fence(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MODEL_API_KEY", "test-credential")
    monkeypatch.setenv("MODEL_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("MODEL_NAME", "test-model")
    monkeypatch.setattr(agent.time, "sleep", lambda _: None)
    calls = 0

    def complete(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            req = SimpleNamespace(method="POST", url="https://example.invalid/v1", headers={})
            resp = SimpleNamespace(status_code=429, headers={}, request=req, text="busy")
            raise agent.APIStatusError("busy", response=resp, body={})
        return SimpleNamespace(choices=[
            SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='```json\n{"ok":true}\n```'))
        ])

    class Client:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=complete))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

    monkeypatch.setattr(agent, "OpenAI", Client)
    assert agent.request_json("test") == {"ok": True}
    assert calls == 2


def todo_engine(tmp_path: Path) -> tuple[Orchestrator, dict]:
    plan = load_plan(Path(__file__).with_name("fixtures") / "todo-plan.json")
    return Orchestrator(plan, tmp_path / "todo.sqlite3"), plan


def test_agent_executor_saves_raw_response_and_evidence(tmp_path, monkeypatch):
    engine, plan = todo_engine(tmp_path)
    task = next(item for item in plan["tasks"] if item["id"] == "T-001")
    raw = '{"files": {"index.html": "<html></html>"}}'

    def fake_request(prompt, *, capture=False):
        assert capture is True
        assert "待办事项" in prompt
        return {"files": {"index.html": "<html></html>"}}, raw

    monkeypatch.setattr(agent_executor, "request_json", fake_request)
    evidence = agent_executor.execute_agent(engine, task, tmp_path / "todo.sqlite3.artifacts")
    assert engine.records["T-001"].status == TaskStatus.AWAITING_ACCEPTANCE
    assert (evidence.parent / "index.html").read_text(encoding="utf-8") == "<html></html>"
    assert (evidence.parent / "model-response.json").exists()
    data = json.loads(evidence.read_text(encoding="utf-8"))
    assert data["sha256"]["index.html"]


def test_agent_executor_rejects_plan_without_specification(tmp_path, monkeypatch):
    plan = load_plan(ROOT / "task-plan-v0.1.yaml")
    engine = Orchestrator(plan, tmp_path / "book.sqlite3")
    task = next(item for item in plan["tasks"] if item["id"] == "T-001")
    with pytest.raises(PlanError, match="specification"):
        agent_executor.execute_agent(engine, task, tmp_path / "book.sqlite3.artifacts")
    assert engine.records["T-001"].status == TaskStatus.READY


def test_agent_executor_keeps_raw_on_request_failure(tmp_path, monkeypatch):
    engine, plan = todo_engine(tmp_path)
    task = next(item for item in plan["tasks"] if item["id"] == "T-001")

    def fake_request(prompt, *, capture=False):
        raise ModelRequestError("模型返回不是有效 JSON", raw="not json")

    monkeypatch.setattr(agent_executor, "request_json", fake_request)
    with pytest.raises(PlanError, match="Agent 执行失败"):
        agent_executor.execute_agent(engine, task, tmp_path / "todo.sqlite3.artifacts")
    record = engine.records["T-001"]
    assert record.status == TaskStatus.FAILED
    target = tmp_path / "todo.sqlite3.artifacts" / "T-001" / f"attempt-{record.attempts}"
    assert (target / "model-response.raw.txt").read_text(encoding="utf-8") == "not json"
    assert (target / "error.json").exists()


def test_agent_executor_reports_array_response(tmp_path, monkeypatch):
    engine, plan = todo_engine(tmp_path)
    task = next(item for item in plan["tasks"] if item["id"] == "T-001")

    def fake_request(prompt, *, capture=False):
        return [], "[]"

    monkeypatch.setattr(agent_executor, "request_json", fake_request)
    with pytest.raises(PlanError, match="files 字段"):
        agent_executor.execute_agent(engine, task, tmp_path / "todo.sqlite3.artifacts")
    assert engine.records["T-001"].status == TaskStatus.FAILED


def test_agent_receives_transitive_source_after_human_approval(tmp_path, monkeypatch):
    plan = load_plan(Path(__file__).with_name("fixtures") / "todo-plan.json")
    first = plan["tasks"][0]
    gate = {**first, "id": "T-002", "type": "human", "depends_on": ["T-001"],
            "outputs": ["approval.txt"]}
    check = {**first, "id": "T-003", "type": "test", "depends_on": ["T-002"],
             "outputs": ["test_page.py"]}
    plan["tasks"].extend([gate, check])
    engine = Orchestrator(plan, tmp_path / "todo.sqlite3")
    root = tmp_path / "artifacts"

    def fake_request(prompt, *, capture=False):
        payload = json.loads(prompt.split("\n", 1)[1])
        if payload["task"]["id"] == "T-001":
            files = {"index.html": "<html></html>"}
        else:
            assert payload["dependencies"] == {"index.html": "<html></html>"}
            files = {"test_page.py": "assert True\n"}
        return {"files": files}, json.dumps({"files": files})

    monkeypatch.setattr(agent_executor, "request_json", fake_request)
    agent_executor.execute_agent(engine, first, root)
    engine.accept("T-001", "reviewer", "页面已打开")
    assert engine.records["T-003"].status == TaskStatus.BLOCKED
    engine.start("T-002")
    engine.submit_result("T-002", "已人工检查页面")
    engine.accept("T-002", "reviewer", "人工检查通过")
    result = agent_executor.execute_agent(engine, check, root)
    assert (result.parent / "test_page.py").is_file()
    assert engine.records["T-003"].status == TaskStatus.AWAITING_ACCEPTANCE


def test_retry_prompt_contains_previous_rejection_reason(tmp_path, monkeypatch):
    engine, plan = todo_engine(tmp_path)
    task = next(item for item in plan["tasks"] if item["id"] == "T-001")
    engine.start("T-001")
    engine.submit_result("T-001", "bad result")
    engine.reject("T-001", "reviewer", "产品范围错误，必须是在线书店")
    engine.retry("T-001")
    captured = {}

    def fake_request(prompt, *, capture=False):
        captured["prompt"] = prompt
        return {"files": {"index.html": "<html></html>"}}, '{"files": {}}'

    monkeypatch.setattr(agent_executor, "request_json", fake_request)
    agent_executor.execute_agent(engine, task, tmp_path / "todo.sqlite3.artifacts")
    assert "产品范围错误" in captured["prompt"]

def test_trial_resumes_failed_node_without_regenerating_verified_artifacts(tmp_path, monkeypatch):
    plan = {
        "plan_id": "trial",
        "specification": "生成静态练习页",
        "requirement_ids": ["R-1"],
        "tasks": [
            {
                "id": key, "name": key, "type": kind, "requirements": ["R-1"],
                "depends_on": deps, "outputs": [output], "acceptance": ["可检查"],
            }
            for key, kind, deps, output in [
                ("T-1", "code", [], "index.html"),
                ("T-2", "test", ["T-1"], "test.js"),
                ("T-3", "human", ["T-2"], "report.md"),
            ]
        ],
    }
    calls = []

    def fake_request(prompt, *, capture):
        task_id = json.loads(prompt.split("\n", 1)[1])["task"]["id"]
        calls.append(task_id)
        if calls == ["T-1", "T-2"]:
            raise ModelRequestError("模型输出被截断")
        output = "index.html" if task_id == "T-1" else "test.js"
        return {"files": {output: "fixture"}}, "{}"

    monkeypatch.setattr(agent_executor, "request_json", fake_request)
    db = tmp_path / "trial.sqlite"
    artifacts = tmp_path / "artifacts"
    trial = Orchestrator(plan, db, trial=True)
    with pytest.raises(PlanError, match="T-2.*截断"):
        agent_executor.run_trial(trial, plan, artifacts)
    assert trial.records["T-1"].status == TaskStatus.ARTIFACT_VERIFIED
    assert trial.records["T-2"].status == TaskStatus.FAILED
    with pytest.raises(PlanError, match="计划内容已改变"):
        Orchestrator(plan, db)

    resumed = Orchestrator(plan, db, trial=True)
    records = agent_executor.run_trial(resumed, plan, artifacts)
    assert calls == ["T-1", "T-2", "T-2"]
    assert records["T-1"].attempts == 1
    assert records["T-2"].attempts == 2
    assert records["T-2"].status == TaskStatus.ARTIFACT_VERIFIED
    assert records["T-3"].attempts == 0
    assert not any(event["event"] == "accepted" for event in resumed.events())

    from orchestrator.assembly import assemble_trial

    preview = assemble_trial(resumed, artifacts)
    assert (preview / "index.html").read_text(encoding="utf8") == "fixture"
    assert (preview / "test.js").is_file()
    with pytest.raises(PlanError):
        resumed.accept("T-1", "tester", "check")
    (artifacts / "T-1" / "attempt-1" / "index.html").write_text("changed", encoding="utf-8")
    with pytest.raises(PlanError, match="T-1 的断点产物校验失败"):
        agent_executor.run_trial(resumed, plan, artifacts)
