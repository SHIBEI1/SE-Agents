from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
from orchestrator.plan import PlanError, compare_plans, load_plan, validate_plan

ROOT = Path(__file__).resolve().parents[1]


def base_plan(outputs):
    return {
        "plan_id": "P",
        "requirement_ids": ["R-1"],
        "tasks": [
            {
                "id": "T-1",
                "name": "task",
                "type": "code",
                "requirements": ["R-1"],
                "depends_on": [],
                "outputs": outputs,
                "acceptance": ["runs"],
            }
        ],
    }


def test_existing_plans_are_valid():
    assert len(load_plan(ROOT / "task-plan-v0.1.yaml")["tasks"]) == 8
    plan = load_plan(Path(__file__).with_name("fixtures") / "todo-plan.json")
    assert plan["tasks"][0]["id"] == "T-001"


@pytest.mark.parametrize(
    "outputs",
    [[], ["../escape.py"], ["C:/escape.py"], ["a\\b.py"], ["/absolute.py"], ["~/x.py"]],
)
def test_unsafe_or_empty_outputs_rejected(outputs):
    with pytest.raises(PlanError):
        validate_plan(base_plan(outputs))


def test_output_can_only_belong_to_one_task():
    plan = base_plan(["same.py"])
    plan["tasks"].append(
        {
            "id": "T-2",
            "name": "other",
            "type": "code",
            "requirements": ["R-1"],
            "depends_on": [],
            "outputs": ["same.py"],
            "acceptance": ["runs"],
        }
    )
    with pytest.raises(PlanError, match="只能有一个负责人"):
        validate_plan(plan)


def test_revision_impact_follows_dependencies_and_keeps_unrelated_task_reusable():
    baseline = base_plan(["a.py"])
    task = baseline["tasks"][0]
    baseline["tasks"] += [
        {**task, "id": "T-2", "depends_on": ["T-1"], "outputs": ["b.py"]},
        {**task, "id": "T-3", "depends_on": ["T-2"], "outputs": ["c.py"]},
        {**task, "id": "T-4", "outputs": ["d.py"]},
    ]
    candidate = deepcopy(baseline)
    candidate["tasks"][0]["acceptance"] = ["verifies the new behavior"]
    impact = compare_plans(baseline, candidate)
    assert impact["changed"] == ["T-1"]
    assert impact["downstream"] == ["T-2", "T-3"]
    assert impact["reuse_candidates"] == ["T-4"]
    assert compare_plans(baseline, baseline, changed_requirements={"R-1"})["revalidate"] == [
        "T-1", "T-2", "T-3", "T-4"
    ]


def test_revision_preview_rejects_dangling_dependency():
    baseline = base_plan(["a.py"])
    candidate = deepcopy(baseline)
    candidate["tasks"][0]["depends_on"] = ["T-missing"]
    with pytest.raises(PlanError, match="依赖不存在的任务：T-missing"):
        compare_plans(baseline, candidate)


def test_revision_restores_original_spec_and_checks_wrapped_plan(monkeypatch):
    from orchestrator import quality

    original = base_plan(["a.py"])
    candidate = deepcopy(original)
    candidate["tasks"].append({
        **candidate["tasks"][0], "id": "T-2", "type": "test", "outputs": ["check.py"]
    })
    spec = "R-1: local check"
    monkeypatch.setattr(quality, "decompose", lambda _: original)
    monkeypatch.setattr(quality, "review_plan", lambda *_: {"score": 95, "findings": []})
    monkeypatch.setattr(quality, "request_json", lambda _: {"plan": candidate})
    result = quality.quality_decompose(spec, max_revisions=1)
    assert result["plan"]["specification"] == spec
    assert result["status"] == "awaiting_confirmation"
    assert len(result["history"]) == 2

    monkeypatch.setattr(quality, "request_json", lambda _: {"plan": {"tasks": []}})
    with pytest.raises(PlanError):
        quality.quality_decompose(spec, max_revisions=1)
