import sqlite3

import pytest

from integration.models import ModelRunner
from integration.schemas import Blackboard, Frame, RunConfig
from integration.storage import Store


def test_old_store_migrates_twice_without_rewriting_history(tmp_path):
    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE calls(id INTEGER PRIMARY KEY, run_id TEXT, task TEXT, role TEXT,
                input_hash TEXT, prompt_hash TEXT, reserved INTEGER, tokens INTEGER,
                usage TEXT, status TEXT, elapsed REAL);
            INSERT INTO calls VALUES(1,'old','score','pm','x','y',10,9,NULL,'ok',2);
            CREATE TABLE activities(id INTEGER PRIMARY KEY, run_id TEXT, created REAL,
                detail TEXT, elapsed REAL);
            INSERT INTO activities VALUES(1,'old',10,'历史记录',2);
        """)
    for _ in range(2):
        store = Store(path)
        (call,) = store.call_log("old")
        assert (
            call["started_at"] is call["finished_at"] is call["span_id"] is call["subject"] is None
        )
        assert call["tokens"] == 9
        (event,) = store.activities("old")
        assert event["revision"] is event["span_id"] is event["parent_span_id"] is None
        assert event["metadata"] == {} and event["detail"] == "历史记录"


@pytest.mark.parametrize(
    "stage,payload,target",
    [
        ("project_file", {"当前文件": {"path": "a.py"}}, "a.py"),
        ("task_execute", {"任务": {"id": "T1"}}, "T1"),
        ("task_review", {"任务": {"id": "T1"}}, "T1"),
        ("review_revision", {"option": {"id": "O2"}}, "O2"),
    ],
)
def test_runner_subject_span_cache_and_revision(tmp_path, monkeypatch, stage, payload, target):
    store = Store(tmp_path / "runs.sqlite")
    config = RunConfig()
    board = Blackboard(idea="测试归因")
    run = store.create(board, config)
    store.begin(run)
    store.set_stage(run, stage, metadata={"gate": "test"})
    (root,) = store.activities(run)
    span = root["span_id"]
    assert span and root["revision"] == 0 and root["metadata"]["gate"] == "test"
    store.publish(run, 0, stage, board)
    if stage == "project_file":
        for path in ("a.py", "b.py"):
            store.activity(run, path, kind="file", state="running", subject=path, span_id=path)
        span = target
        assert store.activities(run)[-1]["parent_span_id"] == root["span_id"]
    monkeypatch.setattr(
        "integration.models.mock_reply",
        lambda *_: {
            "audience": "学生",
            "goal": "验证",
            "constraints": "离线",
        },
    )
    for resume in (False, True):
        runner = ModelRunner(store, run, config, resuming=resume)
        runner.run(stage, "tech", payload, Frame)
        runner.close()
    calls = store.call_log(run, include_cached=True)
    assert [c["status"] for c in calls] == ["ok", "cached"]
    for c in calls:
        assert c["subject"] == target and c["span_id"] == span
        assert 0 < c["started_at"] <= c["finished_at"]
    assert store.activities(run)[-1]["revision"] == 1
    assert store.list_revisions(run)[-1] == {"revision": 1, "base": 0, "stage": stage}


def test_failed_and_interrupted_attempts(tmp_path):
    store = Store(tmp_path / "runs.sqlite")
    config = RunConfig()
    run = store.create(Blackboard(idea="重试"), config)
    store.begin(run)
    first, _ = store.reserve(run, "score", "pm", "x", "y", 10, config)
    store.end_call(first, "invalid_output", None, 0.1, diagnostic="格式错误")
    store.reserve(run, "score", "pm", "x", "y", 10, config)
    store.recover_abandoned()
    calls = store.call_log(run)
    assert [c["status"] for c in calls] == ["invalid_output", "unknown"]
    assert all(c["span_id"] and c["finished_at"] >= c["started_at"] for c in calls)
