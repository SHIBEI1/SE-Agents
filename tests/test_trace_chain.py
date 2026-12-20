import json

import pytest
from assignment1 import funnel, traceability
from orchestrator.plan import validate_plan as validate_standalone
from test_engineering import design, plan
from test_funnel_contract import answer, start, to_scope

from integration.acceptance import render_markdown, trace_matrix
from integration.planning import (
    DesignSpecification,
    DevelopmentPlan,
    Engineering,
    VerificationCase,
    fingerprint,
    validate_baseline,
    validate_plan,
    validate_spec,
)
from integration.schemas import Blackboard
from integration.service import Service


def test_real_chain_reopen_restart_restore_and_signoff(tmp_path):
    service, run = start(tmp_path, max_calls=120, max_tokens=500000)
    to_scope(service, run)
    old = answer(service, run, choice="accept")
    board = service.store.board(run)
    result = trace_matrix(board)
    row = result["rows"][0]
    key = row["requirement_id"]
    assert row["feature_id"] == key and row["scope_confirmed"] and not row["user_confirmed"]
    assert not any(c["task"] == "requirement_trace" for c in service.store.call_log(run))
    assert row["source_ids"] == ["USER-IDEA", "ADR-001"]
    assert row["flows"] == ["FLOW1"] and row["interfaces"] == ["IF1"] and row["entities"] == ["E1"]
    assert row["test_cases"][0]["acceptance_id"] == "AC-" + key
    assert result["tasks"][0]["acceptance_ids"][0] == "AC-" + key
    assert not result["complete"] and not row["evidence"]
    assert row["verification_gaps"] and not result["complete"]
    # A design omission can reuse only a signed row and its original module link.
    draft = board.engineering.design.model_copy(deep=True)
    draft.requirements.pop(0)
    draft.modules[0].requirement_ids.remove(key)
    repaired = funnel.local_repair(board, draft, 1, "engineering_design")
    assert repaired.requirements == board.engineering.requirements.requirements
    assert key in repaired.modules[0].requirement_ids
    funnel.validate_spec(board, repaired)
    assert row["test_cases"][0]["id"] in render_markdown(board.engineering, board=board)
    assert json.loads(json.dumps(result)) == result
    service.execute(
        run,
        reopen=dict(
            target="rename",
            sources=[row["description"]],
            names=["筛选空间"],
            revision=old["revision"],
            cause="user_change",
            evidence="用户要求调整名称",
        ),
    )
    service = Service(tmp_path)
    status = answer(service, run, approve=True)
    assert status["stage"] == "plan_confirm", status
    latest = service.store.board(run)
    changed = trace_matrix(latest)
    assert (
        next(r for r in changed["rows"] if r["requirement_id"] == key)["description"] == "筛选空间"
    )
    assert next(r for r in changed["rows"] if r["requirement_id"] == key)["interfaces"] == ["IF1"]
    assert changed["features"][key]["aliases"] == ["浏览与筛选"]
    assert trace_matrix(service.store.board(run, old["revision"])) == result
    latest.proposal.revision += 1
    with pytest.raises(ValueError, match="签署"):
        traceability.verify_baseline_trace(latest)
    assert not trace_matrix(latest)["complete"]


def test_split_merge_delete_legacy_and_frozen_identity(tmp_path):
    service, run = start(tmp_path)
    to_scope(service, run)
    answer(service, run, choice="accept")
    board = service.store.board(run)
    f = funnel.state(board)
    original = funnel.identities(f)
    f.feature_registry.clear()
    f.stage_snapshots[-1].registry_hash = ""
    assert funnel.identities(f) == original

    def change(kind, sources, names):
        request = funnel.change_request(
            board,
            dict(
                target=kind,
                sources=sources,
                names=names,
                cause="user_change",
                evidence="用户已调整功能",
            ),
            6,
        )
        record = board.decisions[-1].model_copy(
            update={
                "id": f"CHANGE-{len(board.decisions)}",
                "kind": "funnel_reopen",
                "actor": "human",
                "value": {"approve": True},
            }
        )
        board.decisions.append(record)
        funnel.apply_change(board, request, record)
        funnel.guard(board)

    change("split", ["浏览与筛选"], ["浏览", "筛选"])
    split = [funnel.identities(f)[name] for name in ("浏览", "筛选")]
    assert all(f.feature_registry[key]["parents"] == [original["浏览与筛选"]] for key in split)
    change("merge", ["浏览", "筛选"], ["浏览与筛选"])
    merged = funnel.identities(f)["浏览与筛选"]
    assert merged != original["浏览与筛选"] and f.feature_registry[merged]["parents"] == split
    change("delete", ["浏览与筛选"], [])
    assert merged not in funnel.context(board)["requirements"]
    assert f.feature_registry[merged]["retired"]
    f.feature_registry[merged]["parents"] = ["BAD"]
    with pytest.raises(ValueError, match="未经批准"):
        funnel.guard(board)


@pytest.mark.parametrize(
    "bad",
    [
        "用户完成某功能后可以查看操作结果。",
        "操作失败时能够显示失败原因。",
        "系统能够正常运行。",
        "Given 已登录 When 提交 Then 系统正常运行",
    ],
)
def test_empty_outcome(bad):
    spec = DesignSpecification.model_validate(design())
    spec.requirements[0].acceptance = bad
    with pytest.raises(ValueError, match="验收标准"):
        validate_spec(spec)


def test_units_and_frozen_constraints():
    spec = DesignSpecification.model_validate(design())
    spec.constraints += ["响应时间不超过2秒，文件最多1GB，用户至少3人"]
    spec.overview = "响应时间≤2000毫秒，文件最多1024MB"
    validate_spec(spec)
    policy = spec.model_copy(
        update={"constraints": ["访客不得导出数据"], "overview": "访客可以导出数据"}
    )
    with pytest.raises(ValueError, match="冲突"):
        validate_spec(policy)
    for bad in ("响应时间最多3秒", "文件最多900MB", "用户最多2人"):
        with pytest.raises(ValueError):
            validate_spec(spec.model_copy(update={"overview": bad}))
    with pytest.raises(ValueError, match="约束"):
        validate_baseline(spec, spec.model_copy(update={"constraints": []}))


def test_dangling_case_entity_and_task():
    raw = design()
    raw["flows"] = [
        dict(
            id="FLOW",
            requirement_id="R01",
            module_ids=["MOD01"],
            entity_ids=["Missing"],
            steps=["读取账号"],
        )
    ]
    with pytest.raises(ValueError, match="流程"):
        validate_spec(DesignSpecification.model_validate(raw))
    spec = DesignSpecification.model_validate(design())
    tasks = DevelopmentPlan.model_validate(plan())
    tasks.tasks[-1].test_cases = [
        VerificationCase(
            id="TC", acceptance_id="AC-Missing", given="用户A", when="查询", then="返回A"
        )
    ]
    with pytest.raises(ValueError, match="测试用例"):
        validate_plan(tasks, spec)
    tasks.tasks[-1].test_cases.clear()
    tasks.tasks[0].acceptance_ids = ["AC-R02"]
    with pytest.raises(ValueError, match="验收引用"):
        validate_plan(tasks, spec)


def test_draft_and_standalone_contract():
    spec = DesignSpecification.model_validate(design())
    assert spec.model_dump() == design()
    board = Blackboard(idea="查询内容", engineering=Engineering(requirements=spec))
    draft = trace_matrix(board)
    assert not draft["planned"] and draft["spec_hash"] == fingerprint(spec)
    assert not draft["rows"][0]["test_cases"] and draft["rows"][0]["state_label"] == "待拆解"
    standalone = dict(
        specification=spec.model_dump_json(),
        requirement_ids=["R01", "R02"],
        tasks=[
            dict(
                id="T",
                name="实现",
                type="code",
                requirements=["R01", "R02"],
                depends_on=[],
                outputs=["a.py"],
                acceptance=["核对返回内容"],
            )
        ],
    )
    validate_standalone(standalone)
    task = standalone["tasks"][0]
    assert task["module_ids"] == ["MOD01", "MOD02"]
    assert task["test_requirements"]["AC-R02"] == spec.requirements[1].acceptance
    task["acceptance_ids"].append("BAD")
    with pytest.raises(ValueError, match="acceptance_ids"):
        validate_standalone(standalone)
