from test_engineering import design, plan

from integration.acceptance import matrix, render_markdown
from integration.planning import (
    DesignSpecification,
    DevelopmentPlan,
    Engineering,
    TaskProgress,
    fingerprint,
)
from integration.reporting import export_markdown
from integration.schemas import Blackboard, RunConfig


def engineering(statuses=None, *, with_plan=True, spec=None, task_plan=None):
    built = Engineering(design=DesignSpecification.model_validate(spec or design()))
    if not with_plan:
        return built
    built.plan = DevelopmentPlan.model_validate(task_plan or plan())
    built.plan_approval = fingerprint(built.plan)
    statuses = statuses or {}
    built.tasks = {}
    for task in built.plan.tasks:
        spec_status = statuses.get(task.id, "pending")
        if isinstance(spec_status, tuple):
            status, evidence = spec_status
            built.tasks[task.id] = TaskProgress(status=status, evidence=evidence)
        else:
            built.tasks[task.id] = TaskProgress(status=spec_status)
    return built


def test_matrix_maps_requirements_to_modules_tasks_and_acceptance():
    result = matrix(engineering())
    assert result["planned"] and not result["complete"]
    assert [row["requirement_id"] for row in result["rows"]] == ["R01", "R02"]
    first = result["rows"][0]
    assert first["modules"] == ["MOD01"]
    assert first["development_tasks"] == ["T001"]
    assert first["verification_ids"] == ["T003"]
    assert first["state"] == "pending" and first["state_label"] == "待验收"
    assert result["summary"] == {
        "total": 2, "verified": 0, "in_progress": 0, "pending": 2,
        "failed": 0, "blocked": 0, "uncovered": 0,
    }
    assert result["gaps"] == []

    text = render_markdown(engineering())
    assert "## 需求—设计—任务—测试验收矩阵" in text
    assert "| R01 用户可以登录 | Must | MOD01 | T001 | T003(test·待开始) | 待验收 | 无 |" in text
    assert "验收进度：共 2 条需求；待验收 2。" in text


def test_requirement_is_verified_only_when_acceptance_task_passes():
    started = engineering({"T001": "running", "T002": "done"})
    assert [row["state"] for row in matrix(started)["rows"]] == ["in_progress", "in_progress"]

    reviewed = engineering({"T001": "done", "T002": "done", "T003": "review"})
    assert not matrix(reviewed)["complete"]

    accepted = engineering({
        "T001": ("done", "源码已提交并通过独立审查"),
        "T002": ("done", "源码已提交并通过独立审查"),
        "T003": ("done", "测试日志：登录、查询与空数据用例全部通过"),
    })
    result = matrix(accepted)
    assert result["complete"] and result["gaps"] == []
    assert all(row["state"] == "verified" for row in result["rows"])
    assert "测试日志：登录、查询与空数据用例全部通过" in result["rows"][0]["evidence"]
    text = render_markdown(accepted)
    assert "T003(test·已验收)" in text
    assert "验收进度：共 2 条需求；已验收 2。" in text


def test_failed_blocked_and_uncovered_requirements_are_reported():
    failed = matrix(engineering({"T001": "done", "T002": "done", "T003": "failed"}))
    assert all(row["state"] == "failed" for row in failed["rows"])
    assert not failed["complete"]
    assert "R01（Must）验收未通过：T003。" in failed["gaps"]

    blocked = matrix(engineering({"T001": "done", "T002": "blocked"}))
    states = {row["requirement_id"]: row["state"] for row in blocked["rows"]}
    assert states == {"R01": "in_progress", "R02": "blocked"}
    assert "R02（Must）验收受阻：T002。" in blocked["gaps"]

    code_only = plan()
    code_only["tasks"] = [task for task in code_only["tasks"] if task["kind"] == "code"]
    uncovered = matrix(engineering(task_plan=code_only))
    assert all(row["state"] == "uncovered" for row in uncovered["rows"])
    assert "R01（Must）缺少测试或人工验收任务。" in uncovered["gaps"]
    assert not uncovered["complete"]


def test_missing_plan_is_reported_without_false_completion():
    empty = matrix(engineering(with_plan=False))
    assert empty["planned"] is False and empty["rows"] == [] and not empty["complete"]
    assert empty["gaps"] == ["尚未生成任务计划。"]
    assert "尚未生成任务计划。" in render_markdown(engineering(with_plan=False))
    nothing = matrix(Engineering())
    assert nothing["gaps"] == ["尚未生成设计规格与任务计划。"]


def test_markdown_export_appends_acceptance_matrix_after_plan():
    built = engineering({"T001": "done", "T002": "done", "T003": "done"})
    board = Blackboard(idea="笔记社区", engineering=built)
    run = {"name": "笔记社区", "id": "run-1", "revision": 1, "status": "completed"}
    text = export_markdown(board, RunConfig(workflow_mode="planning"), run, [])
    assert text.index("开发任务与执行编排") < text.index("## 需求—设计—任务—测试验收矩阵")
    assert "验收进度：共 2 条需求；已验收 2。" in text
