import json

import pytest
from assignment1 import (
    exploration,
    negotiation,
    phases,
    scope_contract,
    semantic,
    strategies,
    traceability,
)
from assignment1.benchmark import CASES, inspect_specification, measured_quality, run_trial
from assignment1.convergence import result as convergence_result
from streamlit.testing.v1 import AppTest

from integration.benchmark_fixtures import spec_reply
from integration.mock import mock_reply
from integration.models import ModelRunner
from integration.planning import DesignSpecification
from integration.schemas import Assumption, Objection, ProblemObservation, RunConfig, StageBudget
from integration.service import Service
from integration.workflow import Workshop


def start(service, **settings):
    case = CASES["study"]
    identifier = service.create(case.idea, RunConfig(workflow_mode="full", **settings), case.frame)
    return identifier, service.execute(identifier)


def test_parallel_stage_budget_shares_atomic_cap_and_records_partial(tmp_path):
    service = Service(tmp_path)
    identifier, result = start(service, stage_budgets={"problem": StageBudget(max_calls=2)})
    assert result["status"] == "partial"
    board = service.store.board(identifier)
    assert board.deliberation.convergence.status == "BUDGET_EXHAUSTED"
    assert "问题探索阶段" in board.stop_reason
    assert len(service.store.call_log(identifier)) == 2
    assert not board.options and board.proposal is None


def test_stage_token_budget_can_block_while_global_budget_remains(tmp_path):
    service = Service(tmp_path)
    identifier, result = start(service, stage_budgets={"problem": StageBudget(max_tokens=100)})
    assert result["status"] == "partial"
    assert "问题探索阶段剩余 Token" in service.store.board(identifier).stop_reason
    assert not service.store.call_log(identifier)


def test_stage_token_resume_preserves_usage_and_terminal_snapshots(tmp_path):
    service = Service(tmp_path)
    identifier, first = start(
        service, concurrency=1, max_tokens=800_000, stage_budgets={"problem": StageBudget(max_tokens=9_600)},
    )
    assert first["status"] == "partial"
    original_config = service.config(identifier)
    original_calls = service.store.call_log(identifier)
    assert original_calls and service.store.stage_token_usage(identifier, "problem") > 0
    first_snapshot = service.store.board(identifier, first["revision"])
    assert service.resumable_token_phase(first, first_snapshot, original_config) == "problem"

    repeated = service.execute(identifier, budget_revision=first["revision"])
    assert repeated["status"] == "partial" and repeated["revision"] > first["revision"]
    assert service.store.call_log(identifier) == original_calls
    with pytest.raises(ValueError, match="任务版本已更新"):
        service.execute(identifier, budget_revision=first["revision"], stage_token_limit=70_000)
    with pytest.raises(ValueError, match="不得超过整个任务"):
        service.execute(identifier, budget_revision=repeated["revision"], stage_token_limit=original_config.max_tokens + 1)
    resumed = service.execute(identifier, budget_revision=repeated["revision"], stage_token_limit=70_000)
    assert resumed["status"] == "waiting_input"
    assert service.request(identifier)["kind"] == "proposal_confirm"
    assert service.store.call_log(identifier)[:len(original_calls)] == original_calls
    assert service.store.board(identifier, first["revision"]) == first_snapshot
    assert service.store.board(identifier, repeated["revision"]).outcome == "partial"
    assert service.config(identifier).stage_budgets["problem"].max_tokens == 70_000
    assert service.config(identifier).max_tokens == original_config.max_tokens
    assert service.config(identifier).max_negotiation_rounds == original_config.max_negotiation_rounds


def test_phase_budget_carries_across_proposal_return(tmp_path):
    service = Service(tmp_path)
    identifier, initial = start(
        service, decision_policy=False, stage_budgets={"negotiation": StageBudget(max_calls=6)},
    )
    assert initial["status"] == "waiting_input"
    request = service.request(identifier)
    updated = service.execute(identifier, {
        "request_id": request["id"], "reason": "统一文档用词",
        "value": {"approve": False, "feedback": "统一文档用词", "feedback_scope": "wording",
                  "snapshot": request["payload"]["snapshot"]},
    })
    assert updated["status"] == "partial"
    board = service.store.board(identifier)
    assert board.deliberation.convergence.status == "BUDGET_EXHAUSTED"
    assert board.decisions[-1].id in board.deliberation.convergence.pending_ids
    assert not any(row["task"].startswith("revise_feedback_wording:")
                   for row in service.store.call_log(identifier))


def test_round_limit_reports_unfinished_work_beyond_the_response_batch(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "critique" and role == "devil":
            reply["objections"] = [
                {"option_id": "OPT-001", "kind": "technical", "severity": "major",
                 "reason": f"需要处理并发路径 {index}。", "action": "提交可复核的方案。"}
                for index in range(8)
            ] + [
                {"option_id": option["id"], "kind": "technical", "severity": "major",
                 "reason": "这个候选也缺少并发处理。", "action": "验证并发。"}
                for option in payload["options"] if option["id"] != "OPT-001"
            ] + [
                {"option_id": "OPT-002", "kind": kind, "severity": "major",
                 "reason": "需要明确数据使用方式。", "action": "补充材料或人工核对。"}
                for kind in ("factual", "requirement")
            ]
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    trial = run_trial("study", "D", RunConfig(decision_policy=False, max_negotiation_rounds=1), tmp_path)
    assert trial["status"] == "partial" and trial["last_stage"] == "convergence_check"
    pending = trial["unfinished_work"]
    assert pending["verdict"]["status"] == "BUDGET_EXHAUSTED"
    by_option = {item["option_id"]: item for item in pending["candidates"]}
    first = [item for item in by_option["OPT-001"]["objections"] if item["kind"] == "technical"]
    assert len(first) == 8 and {item["status"] for item in first} == {"retained", "open"}
    second = {item["status"] for item in by_option["OPT-002"]["objections"]}
    assert {"awaiting_evidence", "escalated"} <= second
    assert {item["id"] for item in first} <= set(pending["verdict"]["pending_ids"])
    assert trial["draft"] is None


def test_role_assignment_targets_uncovered_choices(tmp_path, monkeypatch):
    requests = {}

    def capture(phase, role, payload):
        if phase == "diverge":
            requests[role] = (payload["exploration_strategy"], payload["strategy_focus"])
        return mock_reply(phase, role, payload)

    monkeypatch.setattr("integration.models.mock_reply", capture)
    service = Service(tmp_path)
    identifier, result = start(service)
    assert result["status"] == "waiting_input"
    board = service.store.board(identifier)
    initial = [row for row in board.deliberation.strategy_allocations if row.phase == "diverge"]
    assert {row.role for row in initial} == set(requests)
    assert {value[0] for value in requests.values()} == {
        "conservative", "user_centric", "innovative", "evidence_driven",
    }
    assert len({tuple(row.focus.items()) for row in initial}) >= 3
    quality = board.deliberation.divergence_quality
    dimension = board.deliberation.exploration_dimensions[-1]
    for option in board.options:
        option.exploration_choices.pop(dimension.id)
    quality.missing_problem_ids = []
    quality.uncovered_dimension_ids = [dimension.id]
    next_turn = strategies.register_secondary(board, "supplement_divergence")
    assert next_turn.strategy == "innovative" and dimension.id in next_turn.focus


def test_mock_protocol_covers_all_variants_and_renders_actual_board(tmp_path):
    config = RunConfig(max_calls=80, max_tokens=480_000)
    trials = {variant: run_trial("study", variant, config, tmp_path) for variant in "ABCD"}
    assert all(record["status"] == "draft_ready" for record in trials.values())
    assert trials["A"]["calls"] == 1
    assert trials["B"]["metrics"]["valid_discussion_events"] is None
    assert trials["C"]["metrics"]["valid_discussion_events"]["count"] > 0
    assert trials["D"]["metrics"]["dimension_coverage"]["rate"] == 1
    assert trials["D"]["metrics"]["requirements_trace_coverage"]["rate"] == 1
    assert all(record["tokens_are_simulated"] for record in trials.values())
    assert all(record["metrics"]["manual_quality"] is None for record in trials.values())
    service = Service(tmp_path / "work" / "study-D")
    identifier = trials["D"]["run_id"]
    board = service.store.board(identifier)
    assert board.engineering.design_approval is None
    source = f"""
import json
from assignment1.discussion_ui import render_discussion
from integration.schemas import Blackboard, RunConfig
board = Blackboard.model_validate_json({board.model_dump_json()!r})
config = RunConfig.model_validate_json({service.config(identifier).model_dump_json()!r})
render_discussion(board, config, json.loads({json.dumps(service.store.call_log(identifier))!r}), "test")
"""
    app = AppTest.from_string(source, default_timeout=15).run()
    assert not app.exception
    assert [item.label for item in app.tabs] == [
        "问题与矩阵", "候选与版本", "观点与异议", "权衡与决策", "需求追踪",
    ]
    model_rows = [table.value.to_dict("records") for table in app.dataframe]
    assert any(row.get("编号") == board.deliberation.problem.hard_constraints[0].id
               for rows in model_rows for row in rows)
    assert any(row.get("事件") == board.deliberation.events[0].id
               for rows in model_rows for row in rows)
    assert any(row.get("来源") == board.deliberation.trace.links[0].source_ids[0]
               for rows in model_rows for row in rows if row.get("需求") == "R01")
    board.deliberation.events[0].evidence_ids = ["UNREGISTERED-EVIDENCE"]
    validity = measured_quality(CASES["study"], board, board.engineering.design)["valid_discussion_events"]
    assert validity["count"] == validity["total"] - 1


def test_benchmark_audits_interfaces_and_acceptance_for_every_variant():
    case = CASES["offline"]
    spec = DesignSpecification.model_validate(spec_reply("benchmark_direct_spec", {"idea": case.idea}))
    spec.overview = "核心功能不依赖云服务。后续版本可以依赖云服务。"
    spec.interfaces[0].contract = "无需联网，但提交盘点仍必须连接云端才能保存。"
    spec.requirements[0].acceptance = "待定"
    spec.interfaces[0].target_module = "MISSING"
    metrics = inspect_specification(case, spec)
    assert metrics["known_spec_violations"] == 1
    match, = metrics["matched_violation_rules"]["依赖云服务"]
    assert match.startswith("接口 I01") and "必须连接云端" in match
    assert not metrics["spec_structure_valid"]
    assert "接口端点模块不存在" in metrics["spec_structure_error"]
    assert metrics["must_module_coverage"]["count"] == 3
    assert metrics["must_without_placeholder_acceptance"]["count"] == 2
    assert metrics["constraint_acceptance_mentions"] == {
        "在 2 GB 内存设备上验收": [], "在断网条件下验收": [],
    }
    spec.interfaces[0].contract = "断网可用。不得要求必须连接云端。"
    assert not inspect_specification(case, spec)["known_spec_violations"]


def test_scope_validation_rejects_an_excluded_feature_and_placeholder_acceptance(tmp_path):
    service = Service(tmp_path)
    identifier, result = start(service)
    assert result["status"] == "waiting_input"
    board = service.store.board(identifier)
    draft = DesignSpecification.model_validate(spec_reply("benchmark_direct_spec", {"idea": CASES["study"].idea}))
    scope_contract.validate_content(board, draft)
    draft.requirements[0].description = "支持预约"
    with pytest.raises(ValueError, match="引入了用户排除的范围"):
        scope_contract.validate_content(board, draft)
    draft.requirements[0].description = "不支持预约"
    draft.requirements[0].acceptance = "待定"
    with pytest.raises(ValueError, match="需要实际可检查"):
        scope_contract.validate_content(board, draft)


def test_model_paraphrase_never_becomes_an_unverified_user_constraint():
    raw = [
        ProblemObservation(category="goals", text="用户希望快速查询座位", origin="user",
                           quote="减少查询时间", source_ids=["USER-GOAL"]),
        ProblemObservation(category="hard_constraints", text="强制单点登录", origin="user",
                           source_ids=["USER-GOAL"]),
        ProblemObservation(category="pain_points", text="有些场所的信息难以找到", origin="user",
                           source_ids=["USER-GOAL"]),
    ]
    goal, pain = exploration.ground_observations(raw, {"USER-GOAL": "减少查询时间"})
    assert goal.origin == "user" and goal.quote == goal.text == "减少查询时间"
    assert pain.origin == "inference" and pain.quote is None


@pytest.mark.parametrize("surface", ["overview", "requirement", "interface"])
def test_scope_gate_checks_each_spec_surface_even_when_reference_ids_overlap(tmp_path, surface):
    service = Service(tmp_path)
    identifier, _ = start(service)
    board = service.store.board(identifier)
    draft = DesignSpecification.model_validate(
        spec_reply("benchmark_direct_spec", {"idea": CASES["study"].idea})
    )
    draft.requirements[0].id = draft.modules[0].id
    draft.modules[0].requirement_ids = [draft.requirements[0].id]
    draft.overview = "后续版本再考虑支持预约。"
    scope_contract.validate_content(board, draft)
    if surface == "overview":
        draft.overview = "首版支持预约。"
    elif surface == "requirement":
        draft.requirements[0].acceptance = "点击确认后提交预约并显示预约编号。"
    else:
        draft.interfaces[0].contract = "接收预约并返回处理状态。"
    with pytest.raises(ValueError, match="引入了用户排除的范围"):
        scope_contract.validate_content(board, draft)


def test_critical_assumption_must_not_be_stated_as_confirmed(tmp_path):
    service = Service(tmp_path)
    identifier, _ = start(service)
    board = service.store.board(identifier)
    option = scope_contract.selected_option(board)
    option.assumptions.append(Assumption(
        id="ASM-LOCAL-1", option_id=option.id, critical=True,
        statement="已取得校方数据接口授权", verification_plan="向数据主管部门核对书面授权。",
    ))
    draft = DesignSpecification.model_validate(spec_reply("benchmark_direct_spec", {"idea": CASES["study"].idea}))
    draft.overview = "系统已取得校方数据接口授权，可直接同步状态。"
    with pytest.raises(ValueError, match="尚待验证"):
        scope_contract.validate_content(board, draft)
    draft.overview = "假设已取得校方数据接口授权，仍需验证。"
    scope_contract.validate_content(board, draft)
    assert "ASM-LOCAL-1" in scope_contract.unresolved_conditions(board)


def test_scope_gate_preserves_no_external_dependency_constraints(tmp_path):
    service = Service(tmp_path)
    case = CASES["rooms"]
    identifier = service.create(
        case.idea, RunConfig(workflow_mode="full"), case.frame,
    )
    service.execute(identifier)
    board = service.store.board(identifier)
    assert "外部日历" in scope_contract.excluded_dependencies(board).values()
    doc = DesignSpecification.model_validate(spec_reply("benchmark_direct_spec", {"idea": case.idea}))
    doc.overview = "首版不依赖外部日历。后续版本可选接入外部日历。"
    scope_contract.validate_content(board, doc)
    for change in ({"overview": "提交预约必须先连接外部日历。"}, {"overview": "须取得外部日历同步许可方可预约。"}):
        with pytest.raises(ValueError, match="被约束排除的强制依赖"):
            scope_contract.validate_content(board, doc.model_copy(update=change))
    doc.interfaces[0].contract = "预约接口需要外部日历令牌作为前提。"
    with pytest.raises(ValueError, match="接口.*被约束排除的强制依赖"):
        scope_contract.validate_content(board, doc)


@pytest.mark.parametrize("invalid_embedded_revision", [None, "reference", "schema", "separate_reference"])
def test_requested_revision_can_be_completed_as_a_separate_model_step(
    tmp_path, monkeypatch, invalid_embedded_revision,
):
    called = []

    def provider(phase, role, payload):
        if phase == "revise_option_design":
            assert "change_reason" not in payload["option"]
            assert any(event["relation"] == "responds_to" for event in payload["history"])
            assert set(payload["option"]["addressed_problem_ids"]) <= payload["problem_items"].keys()
            assert all(
                choice in payload["exploration_choices"][dimension]
                for dimension, choice in payload["option"]["exploration_choices"].items()
            )
            called.append((role, payload["option"]["id"]))
            revised = mock_reply("revise_feedback_option", role, payload)
            if invalid_embedded_revision == "separate_reference":
                refs = revised["option"]["addressed_problem_ids"]
                revised["option"]["addressed_problem_ids"] = [*refs, *refs, "OBJ-015", "HC-01"]
            return {"option": revised["option"], "rationale": revised["reason"]}
        result = mock_reply(phase, role, payload)
        if phase == "critique" and role == "devil":
            assert set(payload["problem"]["goals"][0]) == {"id", "text", "origin"}
            result["objections"].append({
                "option_id": "OPT-001", "kind": "technical", "severity": "major",
                "reason": "更新信息时没有发现变更的机制。", "action": "加入差异核对。",
            })
        if phase == "respond":
            for response in result["responses"]:
                issue = next(row for row in payload["issues"] if row["id"] == response["issue_id"])
                if issue["kind"] == "technical":
                    response.update(action="revise", content="先生成差异清单，再让人工确认发布。")
                    if invalid_embedded_revision:
                        revision = mock_reply("revise_feedback_option", role, payload)["option"]
                        if invalid_embedded_revision == "reference":
                            revision["addressed_problem_ids"] = ["UNREGISTERED-PROBLEM"]
                        else:
                            revision["implementation_path"] = ["超限步骤"] * 7
                        result["revision"] = revision
        if phase == "review_revision":
            assert payload["required_issue_ids"] == [item["id"] for item in payload["issues"]]
            for item in result["findings"]:
                issue = next(row for row in payload["issues"] if row["id"] == item["issue_id"])
                if issue["kind"] == "technical":
                    assert payload["option"]["version"] == 2
                    item.update(verdict="resolved", rationale="新候选已经包含可操作的差异核对。",
                                revision_quote="生成差异清单和复核入口")
        if phase == "score":
            assert all("transitions" not in issue for issue in payload["objections"])
            assert all("change_reason" not in item for item in payload["options"])
            for issue in payload["objections"]:
                if issue["kind"] == "technical":
                    assert issue["latest_transition"]["actor"] == "devil"
        return result

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    identifier, result = start(service)
    assert result["status"] == "waiting_input" and called == [("pm", "OPT-001")]
    board = service.store.board(identifier)
    change = next(row for row in board.objections if row.kind == "technical")
    assert change.status == "resolved" and change.transitions[-1].actor == "devil"
    assert "UNREGISTERED-PROBLEM" not in board.options[0].addressed_problem_ids
    assert set(board.options[0].addressed_problem_ids) <= exploration.problem_items(board).keys()
    assert len(board.options[0].addressed_problem_ids) == len(set(board.options[0].addressed_problem_ids))
    assert any(decision.objection_ids == [change.id] and decision.option_version == 2
               for decision in board.deliberation.design_decisions)


def test_invalid_optional_revision_preserves_original_and_unresolved_issue(tmp_path, monkeypatch):
    service = Service(tmp_path)
    run, _ = start(service)
    board = service.store.board(run)
    option = board.options[0]
    original = option.model_dump()
    issue = Objection(
        id="OBJ-INVALID", option_id=option.id, option_version=option.version, author="devil",
        kind="technical", severity="major", status="awaiting_review",
        reason="缺少状态恢复机制", action="补充恢复机制",
    )
    board.objections.append(issue)
    board.deliberation.pending_revision_requests = {option.id: [issue.id]}

    def provider(phase, role, payload):
        reply = mock_reply("revise_feedback_option", role, payload)
        reply["option"]["addressed_problem_ids"] = ["OBJ-INVALID"]
        return {"option": reply["option"], "rationale": reply["reason"]}

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service.store.begin(run)
    model = ModelRunner(service.store, run, service.config(run))
    phases.prepare_revisions(board, model)
    assert board.options[0].model_dump() == original
    assert option.id not in board.deliberation.pending_revisions
    assert issue.status == "awaiting_review"
    invalid_calls = [c for c in service.store.call_log(run) if c["task"].startswith("revise_option_design:")]
    assert len(invalid_calls) == 3
    assert all("OBJ-INVALID" in c["diagnostic"] and "PG-001" in c["diagnostic"] for c in invalid_calls)
    assert "保留原方案和异议" in service.store.activities(run)[-1]["detail"]


def test_clear_scope_reply_prevents_repeated_questions_without_source_conflict(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        value = mock_reply(phase, role, payload)
        if phase == "problem_explore":
            value["ambiguity"] = "是否支持多个校园"
        if phase == "problem_definition":
            value["question"] = {
                "question": "请确认覆盖范围", "impact": "决定运维边界", "default": "单一校园",
            }
        return value

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    identifier, result = start(service, autonomous_intake=False)
    assert result["status"] == "waiting_input"
    first = service.request(identifier)
    assert first["kind"] == "design_clarify"
    assert service.execute(identifier, {
        "request_id": first["id"], "reason": "明确边界", "value": {"reply": "只在一个校区试点。"},
    })["status"] == "waiting_input"
    assert service.request(identifier)["kind"] == "proposal_confirm"
    assert service.store.board(identifier).deliberation.problem_ambiguity


@pytest.mark.parametrize("legacy_stop", [False, True, "generic_reason"])
def test_problem_confirmation_survives_round_limit_and_applies_default(tmp_path, monkeypatch, legacy_stop):
    service = Service(tmp_path)
    config = RunConfig(workflow_mode="full", max_problem_rounds=1, max_calls=80, max_tokens=480_000)
    identifier = service.create("工具", config)
    if legacy_stop:
        def old_gate(workshop, state):
            board = workshop.load(state, "problem_gate")
            ledger = board.deliberation
            board.outcome, board.stop_reason = "partial", ledger.problem_question["question"]
            if legacy_stop == "generic_reason":
                board.stop_reason = "首版方向仍有事项需要用户明确。"
            ledger.convergence = convergence_result(
                "HUMAN_REQUIRED", board.stop_reason, pending=[ledger.problem.problem_id],
            )
            return workshop.commit(state, "problem_gate", board, halt=True)

        with monkeypatch.context() as patch:
            patch.setattr(Workshop, "problem_gate", old_gate)
            stopped = service.execute(identifier)
        before = service.store.call_log(identifier)
        assert service.can_reopen_problem(stopped, service.store.board(identifier))
        waiting = service.execute(identifier)
        assert service.store.call_log(identifier) == before
    else:
        waiting = service.execute(identifier)
    assert waiting["status"] == "waiting_input"
    request = service.request(identifier)
    assert request["kind"] == "design_clarify" and request["payload"]["problem_clarification"]
    default = request["payload"]["questions"][0]["default"]
    assert "最小版本" in default
    before_problem = [row for row in service.store.call_log(identifier) if row["task"].startswith("problem_")]
    after = service.execute(identifier, chat=(request["id"], "你决定"))
    assert after["status"] == "waiting_input" and service.request(identifier)["kind"] == "proposal_confirm"
    board = service.store.board(identifier)
    decision = next(item for item in board.decisions if item.kind == "design_clarify")
    assert decision.value["accepted_default"] is True and decision.value["reply"] == default
    assert any(goal.text == default and goal.quote is None and goal.origin == "inference"
               and goal.inference_reason for goal in board.deliberation.problem.goals)
    assert not board.stop_reason and board.deliberation.problem_round == 1
    assert [row for row in service.store.call_log(identifier) if row["task"].startswith("problem_")] == before_problem


def test_explicit_product_choice_at_round_limit_advances_without_hidden_pause(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        reply = mock_reply(phase, role, payload)
        if phase == "problem_definition":
            reply["question"] = {
                "question": "是否需要关闭页面后保留数据？",
                "impact": "决定数据存储方式。", "default": "跨会话保留",
                "options": ["跨会话保留", "仅当前页面"],
            }
            reply["user_decision"] = {
                "category": "product_direction", "reason": "存储行为影响首版使用方式。",
                "source_id": "USER-IDEA", "quote": "工具",
            }
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run = service.create("工具", RunConfig(workflow_mode="full", max_problem_rounds=1))
    assert service.execute(run)["status"] == "waiting_input"
    request = service.request(run)
    assert request["payload"]["questions"][0]["requires_user_input"]
    after = service.execute(run, {
        "request_id": request["id"], "value": {"reply": "跨会话保留"}, "reason": "明确数据保留要求",
    })
    assert after["status"] == "waiting_input", after["error"]
    assert service.request(run)["kind"] == "proposal_confirm"
    board = service.store.board(run)
    assert board.deliberation.problem_question is None
    assert any(goal.text == "跨会话保留" and goal.origin == "user"
               for goal in board.deliberation.problem.goals)


def test_convergence_state_is_visible_while_awaiting_human_decision(tmp_path, monkeypatch):
    choice = "发现明显遗漏时，默认切换为列表加筛选。"

    def provider(phase, role, payload):
        if phase == "requirements_spec":
            assert [item["choice"] for item in payload["当前方案的人工裁决"]] == [choice]
            assert "未决问题与分歧" not in payload["选定方案"]["sections"]
            assert all("action" not in issue for issue in payload["关联异议"])
            draft = spec_reply("benchmark_direct_spec", {"idea": CASES["study"].idea})
            requirement = draft["requirements"][0]
            requirement["description"] += choice
            requirement["acceptance"] += choice
            return draft
        response = mock_reply(phase, role, payload)
        if phase == "critique" and role == "user":
            response["objections"] = [
                {"option_id": item["id"], "kind": "value", "severity": "major",
                 "reason": "展示多少候选影响便利性和覆盖。", "action": "由用户选择首版优先方向。"}
                for item in payload["options"]
            ]
        return response

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    identifier, run = start(service, decision_policy=False)
    assert run["status"] == "waiting_input"
    request = service.request(identifier)
    assert request["kind"] == "resolve"
    issue = request["payload"]["issue"]
    convergence = service.store.board(identifier).deliberation.convergence
    assert convergence.status == "HUMAN_REQUIRED"
    assert (convergence.option_id, convergence.option_version) == (
        issue["option_id"], issue["option_version"],
    )
    assert issue["id"] in convergence.pending_ids
    assert service.execute(identifier, {
        "request_id": request["id"], "reason": "采用试点回退规则", "value": {"choice": choice},
    })["status"] == "waiting_input"
    proposal = service.request(identifier)
    assert proposal["kind"] == "proposal_confirm"
    assert service.execute(identifier, {
        "request_id": proposal["id"], "reason": "确认生成需求",
        "value": {"approve": True, "snapshot": proposal["payload"]["snapshot"], "risk_ack": True},
    })["status"] == "waiting_input"
    board = service.store.board(identifier)
    arbitration = next(item for item in board.decisions if item.kind == "resolve" and item.actor == "human")
    adr, = [
        item for item in traceability.approved_decisions(board)
        if arbitration.id in item.source_decision_ids
    ]
    assert adr.objection_ids == [issue["id"]] and adr.consequences == [choice]
    assert adr.option_version == issue["option_version"]
    assert adr.id in board.deliberation.trace.links[0].source_ids
    traceability.verify_baseline_trace(board)
    trace = board.deliberation.trace.links[0]
    trace.source_ids.remove(adr.id)
    with pytest.raises(ValueError, match="每项已确认的设计决策"):
        traceability.verify_baseline_trace(board)


def test_signoff_settles_usage_between_roles_with_a_stage_budget(tmp_path, monkeypatch):
    original = Workshop.parallel

    def parallel(workshop, task):
        assert workshop.store.run(workshop.model.run_id)["stage"] != "signoff"
        return original(workshop, task)

    monkeypatch.setattr(Workshop, "parallel", parallel)
    service = Service(tmp_path)
    identifier, run = start(service)
    assert run["status"] == "waiting_input"
    assert service.request(identifier)["kind"] == "proposal_confirm"
    assert set(service.store.board(identifier).signoffs) == {"pm", "user", "tech", "devil"}


def test_initial_limits_preserve_history_and_remove_invalid_coverage(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        result = mock_reply(phase, role, payload)
        if phase == "diverge" and role == "pm":
            assert payload["candidate_limit"] == 1
            first = result["options"][0]
            result["options"] = [
                dict(first, title="失效引用的目录原型", addressed_problem_ids=["不存在"]),
                dict(first, title="覆盖用户目标的目录原型"),
            ]
        return result

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    identifier, result = start(service, max_initial_options_per_role=1)
    assert result["status"] == "waiting_input"
    board = service.store.board(identifier)
    excluded = next(item for item in board.options if item.title == "失效引用的目录原型")
    assert excluded.status == "superseded" and excluded.claim_ids
    assert excluded.id not in board.shortlist and not excluded.addressed_problem_ids


def test_semantic_uncertainty_retains_both_options(tmp_path):
    service = Service(tmp_path)
    identifier, _ = start(service)
    board = service.store.board(identifier)
    options = {item.id: item for item in board.options}
    pair = ("OPT-001", "OPT-002")
    reply = semantic.SemanticReview(relations=[{
        "left_id": pair[0], "right_id": pair[1], "relationship": "DUPLICATE",
        "feature_matches": [[1, 1]], "rationale": "未证明全部范围相同。",
    }])
    checked, = semantic.conservative_review(options, [pair], reply).relations
    assert checked.relationship == "DISTINCT" and not checked.feature_matches


def test_optional_gaps_do_not_trigger_another_round_when_complete_design_exists(tmp_path):
    service = Service(tmp_path)
    identifier, _ = start(service)
    board = service.store.board(identifier)
    for option in board.options:
        assert option.value
        option.benefits = []
    assert not exploration.quality(board, service.config(identifier)).needs_supplement
    target = board.options[0]
    target.validation_plan = None
    quality = exploration.quality(board, service.config(identifier))
    assert target.id in quality.incomplete_option_ids
    assert not quality.needs_supplement
    assert target.id not in exploration.review_candidates(board, 1)
    for option in board.options:
        option.validation_plan = None
    assert exploration.quality(board, service.config(identifier)).needs_supplement


def test_model_runner_ignores_seed_ids_assigned_by_the_program():
    from integration.models import allowed_generated_annotations

    error = {"type": "extra_forbidden", "loc": ("fusions", 0, "option", "id")}
    assert allowed_generated_annotations("synthesize", [error])
    assert not allowed_generated_annotations("synthesize", [
        error, {"type": "missing", "loc": ("fusions", 0, "option", "title")},
    ])
    assert not allowed_generated_annotations("synthesize", [
        {"type": "extra_forbidden", "loc": ("fusions", 0, "option", "archive")},
    ])
    round_echo = {"type": "extra_forbidden", "loc": ("round",)}
    assert allowed_generated_annotations("supplement_divergence", [round_echo])
    assert not allowed_generated_annotations("synthesize", [round_echo])
    assert not allowed_generated_annotations("supplement_divergence", [
        round_echo, {"type": "missing", "loc": ("fusions",)},
    ])


def test_invalid_optional_fusion_preserves_the_original_candidates(tmp_path, monkeypatch):
    def provider(phase, role, payload):
        if phase == "synthesize":
            return {"fusions": [{"kind": "combine", "parent_option_ids": ["MISSING"]}]}
        return mock_reply(phase, role, payload)

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    identifier, run = start(service)
    assert run["status"] == "waiting_input"
    assert service.request(identifier)["kind"] == "proposal_confirm"
    board = service.store.board(identifier)
    assert board.options and all(not item.parent_option_ids for item in board.options)
    failures = [row for row in service.store.call_log(identifier) if row["task"].startswith("synthesize:")]
    assert len(failures) == 3 and {row["status"] for row in failures} == {"invalid_output"}
    assert all(item.hard_constraint_results for item in board.options if item.id in board.shortlist)


def test_partial_response_leaves_unanswered_objections_open(tmp_path):
    service = Service(tmp_path)
    identifier, _ = start(service)
    board = service.store.board(identifier)
    option = board.options[0]
    first, second = [
        board.objections[0].model_copy(update={
            "id": f"OBJ-LOCAL-{index}", "option_id": option.id, "option_version": option.version,
            "kind": "technical", "severity": "major", "status": "open", "transitions": [],
        }) for index in (1, 2)
    ]
    board.objections.extend([first, second])
    def response(ref):
        return negotiation.Response(issue_id=ref, action="accept", content="记录已回应", rationale="给出依据")

    grounded = negotiation.grounded_responses(option, [first, second], negotiation.Responses(
        responses=[response(first.id), response(first.id), response("OBJ-UNKNOWN")],
    ))
    negotiation.record_responses(board, option, [first], grounded)
    assert first.status == "awaiting_review" and second.status == "open"
    negotiation.route_new_objections(board)
    assert second in negotiation.pending(board)[option.id]
