import json
import sys

import pytest
from assignment3.observability import WorkflowTraceBundle

from integration.cli import main
from integration.demo_sessions import load_demo_sessions
from integration.schemas import Blackboard, RunConfig
from integration.secret_guard import MASK
from integration.storage import Store


def invoke(monkeypatch, capsys, folder, key, fmt):
    monkeypatch.setattr(
        sys, "argv", ["se-agents", "--data-dir", str(folder), "trace", key, "--format", fmt]
    )
    main()
    return capsys.readouterr().out


def test_trace_cli_preserves_active_worker_and_redacts(tmp_path, monkeypatch, capsys):
    store = Store(tmp_path / "workshop.sqlite")
    secret = "observe-private-secret"
    config = RunConfig()
    run = store.create(Blackboard(idea=secret), config)
    store.begin(run)
    store.set_stage(run, "review_revision", metadata={"test": secret})
    key, _ = store.reserve(run, "review_revision", "tech", "x", "y", 100, config)
    store.end_call(key, "invalid_output", None, 1, diagnostic=secret)
    store.reserve(run, "review_revision", "tech", "x", "y", 100, config)
    monkeypatch.setenv("TEST_TRACE_API_KEY", secret)
    before = store.run(run)
    text = invoke(monkeypatch, capsys, tmp_path, run, "json")
    trace = WorkflowTraceBundle.model_validate_json(text)
    assert trace.run_meta["status"] == "running" and trace.model_calls[-1]["status"] == "pending"
    markdown = invoke(monkeypatch, capsys, tmp_path, run, "markdown")
    assert "# 工作流复盘" in markdown
    for output in (text, markdown):
        assert MASK in output and secret not in output
    assert store.run(run) == before and store.call_log(run)[-1]["status"] == "pending"
    assert not (tmp_path / "workshop.worker.lock").exists()


def test_demo_and_unknown_trace(tmp_path, monkeypatch, capsys):
    store = Store(tmp_path / "workshop.sqlite")
    load_demo_sessions(store)
    run = store.list_runs()[0]["id"]
    data = json.loads(invoke(monkeypatch, capsys, tmp_path, run, "json"))
    assert data["schema_version"] == "1.0" and data["spans"] and data["postmortem"]["total_calls"]
    assert "# 工作流复盘" in invoke(monkeypatch, capsys, tmp_path, run, "markdown")
    with pytest.raises(SystemExit) as error:
        invoke(monkeypatch, capsys, tmp_path, "missing", "json")
    assert error.value.code == 2
    assert "找不到" in capsys.readouterr().err
