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
    assert graph["groups"][0]["nodes"][-1]["state"] == "pending"

    store.begin(source)
    for stage in ("technical_report", "report_scope", "report_review", "technical_report"):
        store.set_stage(source, stage)
    board.technical_report = TechnicalReport(model="测试", sections={"范围": "报修和查询"})
    board.outcome = "completed"
    store.publish(source, 0, "technical_report", board)
    store.finish(source, "completed")

    build_board = board.model_copy(update={
        "outcome": None,
        "project_build": ProjectBuild(
            source_run_id=source, source_revision=1, report_hash="test",
            source_name="报修方案", source_report_partial=False, directory=str(tmp_path / "project"),
        ),
    })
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
    assert [item["title"] for item in construction["nodes"]].count("app.py") == 1
    assert construction["nodes"][-1]["state"] == "failed"

    store.delete(source)
    orphan = workflow_graph(store, store.run(build), build_board, config)
    assert [item["title"] for item in orphan["groups"][0]["nodes"]] == [
        "提交软件想法", "项目方案已生成",
    ]
