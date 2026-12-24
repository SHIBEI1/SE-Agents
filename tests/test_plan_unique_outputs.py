"""回归：产物归属冲突必须在计划生成/确认阶段暴露，而不是等到 handoff。

真实 API 运行中 T001 与 T002 都声明 index.html，计划被确认并编排完成后，
handoff 才由 orchestrator.plan 拒绝，此时已无法自愈。
"""

import json

import pytest

from integration.models import ModelInvalidOutput, ModelRunner
from integration.planning import (
    DesignSpecification,
    DevelopmentPlan,
    validate_plan,
    validate_unique_outputs,
)
from integration.schemas import RunConfig
from integration.service import Service


def design():
    return {
        "title": "四则运算练习", "overview": "基于已提供的设计实现首版核心操作。",
        "requirements": [
            {"id": "R01", "description": "显示题目", "priority": "Must",
             "acceptance": "页面显示初始题目与计分"},
            {"id": "R02", "description": "提交答案", "priority": "Must",
             "acceptance": "提交后显示判定与计分"},
        ],
        "modules": [
            {"id": "MOD01", "name": "页面", "responsibility": "渲染元素", "requirement_ids": ["R01"]},
            {"id": "MOD02", "name": "逻辑", "responsibility": "判分与计分", "requirement_ids": ["R02"]},
        ],
        "interfaces": [], "constraints": [], "assumptions": [],
    }


def plan():
    def task(key, requirement, module, dependencies, kind="code"):
        return {
            "id": key, "title": f"实现 {requirement}", "kind": kind, "owner": "开发Agent",
            "requirement_ids": [requirement], "module_ids": [module],
            "depends_on": dependencies, "deliverables": [f"{key}.py"],
            "done_criteria": ["运行对应功能的验收用例，输出与接口约定一致"],
            "estimate_hours": 2, "priority": "Must",
        }
    tasks = [task("T001", "R01", "MOD01", []), task("T002", "R02", "MOD02", [])]
    testing = task("T003", "R01", "MOD01", ["T001", "T002"], "test")
    testing["requirement_ids"] = ["R01", "R02"]
    testing["module_ids"] = ["MOD01", "MOD02"]
    tasks.append(testing)
    return {"tasks": tasks, "rationale": "两个模块可独立实现，再合并验收。"}


def conflicting_plan():
    value = plan()
    value["tasks"][1]["deliverables"] = ["T001.py"]
    return value


def test_unique_outputs_rejected_before_plan_confirm():
    bad = DevelopmentPlan.model_validate(conflicting_plan())
    with pytest.raises(ValueError, match="每个产物只能有一个负责人"):
        validate_unique_outputs(bad)
    with pytest.raises(ValueError, match="T001 和 T002"):
        validate_plan(bad, DesignSpecification.model_validate(design()))
    validate_unique_outputs(DevelopmentPlan.model_validate(plan()))


def test_model_retries_when_plan_shares_an_output(tmp_path, monkeypatch):
    service = Service(tmp_path)
    config = RunConfig()
    run_id = service.create("产物归属冲突重试", config)
    service.store.begin(run_id)
    payload = {"设计规格": design()}
    monkeypatch.setattr("integration.models.mock_reply", lambda *args: conflicting_plan())
    runner = ModelRunner(service.store, run_id, config)
    with pytest.raises(ModelInvalidOutput, match="每个产物只能有一个负责人"):
        runner.run("task_decompose", "pm", payload, DevelopmentPlan, validate_unique_outputs)
    assert len(service.store.call_log(run_id)) == 3
    task = service.store.call_log(run_id)[0]["task"]
    assert service.store.cached(run_id, task) is None


def test_stale_cached_plan_is_invalidated_by_validation(tmp_path, monkeypatch):
    """旧会话缓存的不合规计划，续跑时必须失效并重新生成，而不是直接复用。"""
    service = Service(tmp_path)
    config = RunConfig()
    run_id = service.create("产物归属缓存自愈", config)
    service.store.begin(run_id)
    payload = {"设计规格": design()}
    good = plan()
    monkeypatch.setattr("integration.models.mock_reply", lambda *args: good)
    runner = ModelRunner(service.store, run_id, config)
    runner.run("task_decompose", "pm", payload, DevelopmentPlan, validate_unique_outputs)
    task = service.store.call_log(run_id)[0]["task"]
    cached = service.store.cached(run_id, task)
    assert cached

    service.store.invalidate_cached(run_id, task, cached)
    service.store.cache(run_id, task, json.dumps(conflicting_plan(), ensure_ascii=False))
    resumed = ModelRunner(service.store, run_id, config, resuming=True)
    result = resumed.run("task_decompose", "pm", payload, DevelopmentPlan, validate_unique_outputs)
    assert [t.deliverables for t in result.tasks][:2] == [["T001.py"], ["T002.py"]]
    assert json.loads(service.store.cached(run_id, task))["tasks"][1]["deliverables"] == ["T002.py"]
