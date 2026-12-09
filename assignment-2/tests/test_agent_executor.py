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
