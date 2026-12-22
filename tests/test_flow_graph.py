import json

from assignment3.flow_graph import workflow_graph

from integration.schemas import Blackboard, ProjectBuild, RunConfig, TechnicalReport
from integration.service import Service


def test_flow_graph_links_report_to_its_build_and_preserves_failure(tmp_path):
    store = Service(tmp_path).store
    config = RunConfig(technical_mode=True)
    board = Blackboard(idea="校园报修")
    source = store.create(board, config)
    store.begin(source)
    store.set_stage(source, "design_probe")
    store.set_stage(source, "design_clarify")
    store.finish(source, "waiting_input")
    graph = workflow_graph(store, store.run(source), board, config)
    assert graph["groups"][0]["nodes"][2]["state"] == "waiting"
    assert [item["title"] for item in graph["groups"][0]["nodes"]] == [
        "提交软件想法",
        "规划技术设计",
        "澄清关键问题",
    ]

    store.begin(source)
    for stage in ("technical_report", "report_scope", "report_review", "technical_report"):
        store.set_stage(source, stage)
    board.technical_report = TechnicalReport(model="测试", sections={"范围": "报修和查询"})
    board.outcome = "completed"
    store.publish(source, 0, "technical_report", board)
    store.finish(source, "completed")

    build_board = board.model_copy(
        update={
            "outcome": None,
            "project_build": ProjectBuild(
                source_run_id=source,
                source_revision=1,
                report_hash="test",
                source_name="报修方案",
                source_report_partial=False,
                directory=str(tmp_path / "project"),
            ),
        }
    )
    build = store.create(build_board, config)
    store.begin(build)
    store.set_stage(build, "project_file")
    store.activity(build, "生成中", kind="file", state="running", subject="app.py")
    store.activity(build, "没有源码", 1, kind="file", state="failed", subject="app.py")
    store.finish(build, "failed", "生成失败")

    from_source = workflow_graph(store, store.run(source), board, config)
    from_build = workflow_graph(store, store.run(build), build_board, config)
    assert from_source == from_build
    report, construction = from_build["groups"]
    titles = [item["title"] for item in report["nodes"]]
    assert titles.index("编写详细需求") < titles.index("汇总技术报告")
    assert titles.count("项目方案已生成") == 1
    assert [item["state"] for item in construction["nodes"] if item["title"] == "app.py"] == [
        "failed"
    ]
    assert all(item.get("phase") != "project_verify" for item in construction["nodes"])

    store.delete(source)
    orphan = workflow_graph(store, store.run(build), build_board, config)
    assert [item["title"] for item in orphan["groups"][0]["nodes"]] == [
        "提交软件想法",
        "项目方案已生成",
    ]


def named_edges(graph, kind):
    titles = {step["id"]: step["title"] for group in graph["groups"] for step in group["nodes"]}
    return {
        (titles[edge["source"]], titles[edge["target"]], edge.get("label"))
        for edge in graph["edges"]
        if edge["kind"] == kind
    }


def test_expert_branches_split_and_join_from_recorded_stages(tmp_path):
    store = Service(tmp_path).store
    config = RunConfig(workflow_mode="full")
    board = Blackboard(idea="校园报修")
    run = store.create(board, config)
    store.begin(run)
    for stage in (
        "frame",
        "problem_explore",
        "problem_definition",
        "problem_gate",
        "diverge",
        "cluster",
    ):
        store.set_stage(run, stage)
    graph = workflow_graph(store, store.run(run), board, config)
    experts = {step["title"] for step in graph["groups"][0]["nodes"] if "parallel" in step}
    taken = named_edges(graph, "taken")
    assert len(experts) == 4
    assert {source for source, target, _ in taken if target in experts} == {"核对问题目标和范围"}
    assert {target for source, target, _ in taken if source in experts} == {"合并方案"}


def test_build_edges_distinguish_serial_files_dependencies_and_rework(tmp_path):
    store = Service(tmp_path).store
    config = RunConfig(technical_mode=True)
    board = Blackboard(idea="校园报修")
    source = store.create(board, config)
    board.project_build = ProjectBuild(
        source_run_id=source,
        source_revision=0,
        report_hash="test",
        source_name="报修方案",
        source_report_partial=False,
        directory=str(tmp_path / "project"),
    )
    run = store.create(board, config)
    store.begin(run)
    store.set_stage(run, "project_clarify")
    store.set_stage(run, "project_plan")
    store.cache(
        run,
        "project_plan:fixture",
        json.dumps(
            {
                "contracts": "共享契约",
                "files": [
                    {"path": "db.py", "purpose": "数据库", "dependencies": []},
                    {"path": "README.md", "purpose": "说明", "dependencies": []},
                    {"path": "app.py", "purpose": "入口", "dependencies": ["db.py"]},
                ],
            }
        ),
    )
    store.set_stage(run, "project_file")
    store.activity(run, "开始生成", kind="file", state="running", subject="db.py")
    partial = workflow_graph(store, store.run(run), board, config)
    files = [step for step in partial["groups"][1]["nodes"] if "file" in step]
    assert [step["file"] for step in files] == ["db.py"]
    assert files[0]["running_since"] == files[0]["time"]
    assert files[0]["purpose"] == "数据库"
    assert not named_edges(partial, "dependency")
    for file in ("db.py", "README.md", "app.py"):
        store.activity(run, "生成完成", elapsed=1, kind="file", state="completed", subject=file)
    store.set_stage(run, "project_review")
    store.set_stage(run, "project_verify")
    store.activity(run, "验收未通过", kind="acceptance", state="failed", subject="首次验收")
    store.set_stage(run, "project_runtime_repair")
    store.set_stage(run, "project_file")
    store.activity(run, "修复完成", kind="file_repair", state="completed", subject="app.py")
    store.set_stage(run, "project_verify")
    store.activity(run, "验收通过", kind="acceptance", state="passed", subject="修复后复验")
    store.set_stage(run, "project_build")
    graph = workflow_graph(store, store.run(run), board, config)
    db = next(step for step in graph["groups"][1]["nodes"] if step.get("file") == "db.py")
    assert db["id"] == files[0]["id"]
    assert db["duration"] == 1 and "running_since" not in db
    assert named_edges(graph, "dependency") == {("db.py", "app.py", None)}
    assert {
        ("db.py", "README.md", None),
        ("README.md", "app.py", None),
        ("首次验收", "定位运行失败并规划修复", "验收失败"),
    } <= named_edges(graph, "taken")
    assert not named_edges(graph, "possible")


def test_report_summary_is_hidden_until_the_real_aggregation_stage(tmp_path):
    store = Service(tmp_path).store
    config = RunConfig(technical_mode=True)
    board = Blackboard(idea="校园报修")
    run = store.create(board, config)
    graph = workflow_graph(store, store.run(run), board, config)
    assert [step["title"] for step in graph["groups"][0]["nodes"]] == ["提交软件想法"]
    store.begin(run)

    def report_states():
        graph = workflow_graph(store, store.run(run), board, config)
        return {step["title"]: step["state"] for step in graph["groups"][0]["nodes"]}

    store.set_stage(run, "design_clarify")
    store.set_stage(run, "technical_report")
    assert "汇总技术报告" not in report_states()
    for stage in (
        "report_scope",
        "report_architecture",
        "report_delivery",
        "report_tests",
        "report_review",
    ):
        store.set_stage(run, stage)
        states = report_states()
        assert "汇总技术报告" not in states
        assert "项目方案已生成" not in states

    store.set_stage(run, "technical_report")
    graph = workflow_graph(store, store.run(run), board, config)
    summary = next(step for step in graph["groups"][0]["nodes"] if step["title"] == "汇总技术报告")
    assert summary["state"] == "running"
    assert summary["running_since"] == summary["time"]
    assert "项目方案已生成" not in report_states()

    board.technical_report = TechnicalReport(model="测试", sections={"范围": "报修和查询"})
    store.publish(run, 0, "technical_report", board)
    store.finish(run, "completed")
    states = report_states()
    assert states["汇总技术报告"] == states["项目方案已生成"] == "completed"


def test_planning_dag_status_critical_calls_and_human_decision(tmp_path):
    from integration.planning import DevelopmentPlan, Engineering, TaskProgress
    from integration.schemas import Decision

    def task(key, deps, hours):
        return dict(
            id=key,
            title=key,
            kind="code",
            owner="工程师",
            requirement_ids=["R1"],
            module_ids=["M1"],
            depends_on=deps,
            deliverables=[key + ".py"],
            done_criteria=["验收通过"],
            estimate_hours=hours,
            priority="Must",
        )

    plan = DevelopmentPlan(
        tasks=[task("T1", [], 3), task("T2", [], 1), task("T3", ["T1", "T2"], 1)], rationale="并行"
    )
    eng = Engineering(
        plan=plan,
        tasks={
            "T1": TaskProgress(status="running"),
            "T2": TaskProgress(status="done"),
            "T3": TaskProgress(status="blocked"),
        },
    )
    store = Service(tmp_path).store
    config = RunConfig(workflow_mode="planning")
    board = Blackboard(idea="导入", engineering=eng)
    run = store.create(board, config)
    store.begin(run)
    store.set_stage(run, "plan_confirm")
    board.decisions.append(
        Decision(
            id="D1",
            kind="plan_confirm",
            actor="human",
            reason="同意计划",
            value={"approve": True},
            answered_at=store.activities(run)[0]["created"],
        )
    )
    store.publish(run, 0, "plan_confirm", board)
    store.set_stage(run, "task_execute")
    key, _ = store.reserve(run, "task_execute", "tech", "x", "y", 100, config, subject="T1")
    store.end_call(
        key,
        "ok",
        dict(total_tokens=42, prompt_tokens=37, completion_tokens=5, prompt_cache_hit_tokens=8),
        1,
    )
    graph = workflow_graph(store, store.run(run), board, config)
    (group,) = graph["groups"]
    assert group["title"] == "技术编排"
    steps = group["nodes"]
    assert (
        next(n for n in steps if n.get("phase") == "plan_confirm")["decisions"][0]["reason"]
        == "同意计划"
    )
    tasks = {n["task_id"]: n for n in steps if "task_id" in n}
    assert {k for k, n in tasks.items() if n["critical"]} == {"T1", "T3"}
    assert tasks["T1"]["state"] == "running" and tasks["T3"]["state"] == "blocked"
    assert tasks["T1"]["tokens"] == 42 and tasks["T1"]["cached_tokens"] == 8
    assert tasks["T1"]["calls"][0]["subject"] == "T1" and tasks["T1"]["revision"] == 1
    assert not tasks["T2"]["calls"]
    assert {(e["source"], e["target"]) for e in graph["edges"] if e["kind"] == "dependency"} == {
        ("task:T1", "task:T3"),
        ("task:T2", "task:T3"),
    }
    assert not any(e["source"].startswith("task:") and e["kind"] == "taken" for e in graph["edges"])
    board.engineering.tasks["T1"].status = "review"
    store.publish(run, 1, "task_update", board)
    next_graph = workflow_graph(store, store.run(run), board, config)
    assert (
        next(t for t in next_graph["groups"][0]["nodes"] if t["id"] == "task:T1")["state"]
        == "review"
    )


def test_file_attribution_separates_repairs(tmp_path):
    store = Service(tmp_path).store
    board = Blackboard(idea="构建")
    config = RunConfig()
    run = store.create(board, config)
    store.begin(run)
    store.set_stage(run, "project_file")
    for kind, tokens in (("file", 20), ("file_repair", 35)):
        for state in ("running", "completed"):
            store.activity(run, "生成", kind=kind, state=state, subject="app.py", span_id=kind)
            if state == "running":
                key, _ = store.reserve(
                    run, "project_file", "tech", "x", "y", 100, config, subject="app.py"
                )
                store.end_call(key, "ok", dict(total_tokens=tokens), 1)
    from assignment3.flow_graph import stages

    files = [step for _, step in stages(store, store.run(run), build=True) if step.get("file")]
    assert [s["calls"][0]["tokens"] for s in files] == [20, 35]


def test_panel_opens_for_non_build(tmp_path, monkeypatch):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("SE_AGENTS_DATA_DIR", str(tmp_path))
    store = Service(tmp_path).store
    run = store.create(Blackboard(idea="观测面板"), RunConfig())
    app = AppTest.from_file(
        str(Path(__file__).parents[1] / "integration/app.py"), default_timeout=30
    ).run()
    app.button(key="select-" + run).click().run()
    app.button(key="toggle-build-panel").click().run()
    assert not app.exception
    assert app.button(key="toggle-build-panel").label == "收起观测"
    assert [t.label for t in app.tabs[:4]] == ["流程图", "运行观测", "执行交互", "追溯复盘"]
