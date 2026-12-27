import json

import pytest
from assignment3.observability import (
    WorkflowTraceBundle,
    build_postmortem,
    collect_trace,
    diff_revisions,
    render_postmortem_json,
    render_postmortem_markdown,
)

from integration.demo_sessions import load_demo_sessions
from integration.planning import Engineering, TaskProgress
from integration.schemas import Blackboard, Decision, Objection, Option, ProjectBuild, RunConfig
from integration.secret_guard import MASK
from integration.storage import Store


def test_demo_links_and_historical_fallback_are_read_only(tmp_path):
    store = Store(tmp_path / "demo.sqlite")
    load_demo_sessions(store)
    before = store.list_runs()
    assert len(before) == 3
    linked = False
    for row in before:
        trace = collect_trace(store, row["id"])
        assert trace.schema_version == "1.0" and trace.postmortem.total_calls
        assert trace.postmortem == build_postmortem(trace)
        assert sum(len(s.calls) for s in trace.spans) == len(trace.model_calls)
        assert trace.postmortem.total_calls == sum(
            len(store.call_log(run["id"])) for run in trace.run_meta["runs"]
        )
        if len(trace.run_meta["runs"]) == 2:
            linked = True
            assert {s.group for s in trace.spans} == {"A1", "A2", "Build"}
        assert WorkflowTraceBundle.model_validate_json(trace.model_dump_json()) == trace
    assert linked
    assert before == store.list_runs()

    # 独立最小 fixture：覆盖历史无 span_id/started_at 记录回退与孤儿构建任务（source_run_id 不存在）
    legacy_store = Store(tmp_path / "history.sqlite")
    cfg = RunConfig(workflow_mode="legacy")
    orphan_board = Blackboard(
        idea="孤儿历史构建",
        project_build=ProjectBuild(
            source_run_id="missing_source",
            source_revision=0,
            source_name="历史项目",
            source_report_partial=False,
            directory="legacy-dir",
            report_hash="0" * 64,
        ),
    )
    orphan_id = legacy_store.create(orphan_board, cfg)
    with legacy_store.connect(write=True) as db:
        db.execute(
            "INSERT INTO calls (run_id, task, role, input_hash, prompt_hash, reserved, tokens, status, elapsed) "
            "VALUES (?, 'project_plan:tech:abc:def', 'tech', 'abc', 'def', 100, 50, 'ok', 1.2)",
            (orphan_id,),
        )
    before_legacy = legacy_store.list_runs()
    orphan_trace = collect_trace(legacy_store, orphan_id)
    assert orphan_trace.schema_version == "1.0" and orphan_trace.postmortem.total_calls == 1
    assert orphan_trace.run_meta.get("source_run_id") == "missing_source"
    assert any(c["started_at"] is None and c["span_id"] for c in orphan_trace.model_calls)
    assert WorkflowTraceBundle.model_validate_json(orphan_trace.model_dump_json()) == orphan_trace
    assert before_legacy == legacy_store.list_runs()
    with legacy_store.connect() as db:
        assert not db.execute("SELECT 1 FROM calls WHERE span_id IS NOT NULL").fetchone()


@pytest.mark.parametrize(
    "mode,stage,group",
    [
        ("legacy", "frame", "A1"),
        ("planning", "task_decompose", "A2"),
        ("full", "requirements_spec", "A1"),
    ],
)
def test_metrics_redacted_exports_and_waits(tmp_path, monkeypatch, mode, stage, group):
    store = Store(tmp_path / "test.sqlite")
    secret = "test-sensitive-key"
    config = RunConfig(workflow_mode=mode)
    board = Blackboard(idea=secret)
    run = store.create(board, config)
    store.begin(run)
    store.set_stage(run, stage)
    for i in range(6):
        key, _ = store.reserve(run, f"{stage}:{i}", "pm", "x", "y", 12, config)
        store.end_call(
            key,
            "invalid_output",
            dict(prompt_tokens=10, completion_tokens=2, total_tokens=12, prompt_cache_hit_tokens=4),
            i + 1,
            diagnostic=secret,
        )
    store.record_cached(run, stage, "pm", "x", "y")
    store.finish(run, "waiting_input")
    gate = store.activities(run)[-1]
    board.decisions.append(
        Decision(
            id="D1",
            actor="human",
            kind="frame",
            reason=secret,
            value={},
            answered_at=gate["created"] + 7,
        )
    )
    store.publish(run, 0, stage, board)
    store.add_chat_message(run, "Q", "question", secret)
    store.set_stage(run, "plan_repair", metadata={"reason": secret})
    store.finish(run, "failed", secret)
    monkeypatch.setenv("TEST_OBSERVABILITY_API_KEY", secret)
    trace = collect_trace(store, run)
    assert trace.spans[0].group == group
    report = trace.postmortem
    assert report.total_calls == 6 and report.total_tokens == 72
    assert report.cache_hit_rate == pytest.approx(0.4)
    assert len(report.top_calls) == 5 and report.top_calls[0]["duration_s"] == 6
    assert report.human_interventions == 1 and report.human_duration_s == 7
    assert report.rework_count == 1 and report.rework_paths[0]["from_stage"] == stage
    assert report.root_causes and report.total_duration_s == store.run(run)["elapsed"]
    for output in (
        str(store.trace_bundle(run)),
        trace.model_dump_json(),
        report.model_dump_json(),
        render_postmortem_json(trace),
        render_postmortem_markdown(trace),
    ):
        assert secret not in output and MASK in output
    assert json.loads(trace.model_dump_json())["schema_version"] == "1.0"
    assert store.board(run).idea == secret


def test_revision_diff_tracks_domain_ids(tmp_path):
    store = Store(tmp_path / "revisions.sqlite")
    board = Blackboard(
        idea="版本比较",
        options=[
            Option(
                id="O1",
                title="方案",
                approach="离线",
                value="可用",
                features=["搜索"],
                limitations="本地",
                claim_ids=[],
                assumptions=[],
            )
        ],
        objections=[
            Objection(
                id="I1",
                option_id="O1",
                kind="technical",
                severity="major",
                reason="成本",
                action="复核",
                author="pm",
            )
        ],
        engineering=Engineering(
            tasks={"T1": TaskProgress(status="ready")},
            schedule_rows=[
                dict(task_id="T1", batch=1, earliest_start=0, earliest_finish=1, critical=True)
            ],
            design=dict(
                title="设计",
                overview="本地搜索",
                requirements=[
                    dict(id="R1", description="搜索", priority="Must", acceptance="匹配")
                ],
                modules=[dict(id="M1", name="索引", responsibility="检索", requirement_ids=["R1"])],
            ),
        ),
    )
    run = store.create(board, RunConfig())
    board.options[0].status = "rejected"
    board.objections[0].status = "resolved"
    board.engineering.design.requirements[0].description = "模糊搜索"
    board.engineering.design.modules[0].name = "全文索引"
    board.engineering.tasks["T1"].status = "running"
    board.engineering.schedule_rows[0].batch = 2
    store.publish(run, 0, "task_update", board)
    diff = diff_revisions(store, run, 0, 1)
    assert diff.candidates.changed["O1"]["after"]["status"] == "rejected"
    assert diff.closed_objections == ["I1"]
    assert diff.requirements.changed["R1"]["before"]["description"] == "搜索"
    assert diff.modules.changed["M1"]["after"]["name"] == "全文索引"
    task = diff.tasks.changed["T1"]["after"]
    assert task["status"] == "running" and task["schedule"]["batch"] == 2
    store.publish(run, 1, "reset", Blackboard(idea="空白"))
    assert "R1" in diff_revisions(store, run, 1, 2).requirements.removed
    assert "I1" in diff_revisions(store, run, 2, 1).objections.added
