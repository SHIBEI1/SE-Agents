from __future__ import annotations

from pathlib import Path

import pytest

from orchestrator.plan import PlanError, load_plan, validate_plan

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
    for name in ("agent-plan.json", "todo-plan.json"):
        plan = load_plan(ROOT / "data" / name)
        assert len(plan["tasks"]) == 9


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
