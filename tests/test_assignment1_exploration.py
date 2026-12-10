import copy

import pytest
from assignment1 import exploration, semantic

from integration.mock import mock_reply
from integration.schemas import Blackboard, Deliberation, Frame, RunConfig
from integration.service import Service

IDEA = "为学生提供校园自习空间查询"
FRAME = Frame(audience="学生", goal="减少寻找空座的时间", constraints="不得要求登录；优先无障碍体验")


def start(service, idea=IDEA, frame=FRAME, **config):
    run_id = service.create(idea, RunConfig(workflow_mode="full", **config), frame)
    return run_id, service.execute(run_id)


def test_problem_definition_keeps_user_facts_and_matrix_choices(tmp_path):
    service = Service(tmp_path)
    run_id, row = start(service)
    assert row["status"] == "waiting_input"
    assert service.request(run_id)["kind"] == "proposal_confirm"
    board = service.store.board(run_id)
    problem = board.deliberation.problem
    assert problem.goals[0].text == FRAME.goal
    assert problem.goals[0].quote == FRAME.goal
    assert problem.goals[0].source_ids == ["USER-GOAL"]
    assert [item.text for item in problem.hard_constraints] == ["不得要求登录"]
    assert [item.text for item in problem.preferences] == ["优先无障碍体验"]
    assert problem.assumptions and problem.assumptions[0].origin == "hypothesis"
    assert problem.pain_points[0].origin == "inference"
    assert set(board.deliberation.problem_views) == {"pm", "user", "tech", "devil"}
    ledger = board.deliberation
    dimensions = {dim.id: {c.id for c in dim.choices} for dim in ledger.exploration_dimensions}
    assert all(option.exploration_choices.keys() == dimensions.keys() for option in board.options)
    assert all(choice in dimensions[dim_id] for option in board.options
               for dim_id, choice in option.exploration_choices.items())
    assert set(ledger.divergence_quality.coverage_by_dimension) == set(dimensions)
    assert not ledger.divergence_quality.needs_supplement
    other, _ = start(service, "教室会议室预约系统")
    assert {dim.label for dim in service.store.board(other).deliberation.exploration_dimensions} != {
        dim.label for dim in ledger.exploration_dimensions
    }


def test_major_scope_ambiguity_is_clarified_before_solution_search(tmp_path):
    service = Service(tmp_path)
    run_id, pending = start(service, "工具", None)
    assert pending["status"] == "waiting_input"
    request = service.request(run_id)
    assert request["kind"] == "design_clarify"
    assert not any(call["task"].startswith("diverge:") for call in service.store.call_log(run_id))
    clarification = "减少学生在下课后寻找空教室的时间"
    row = service.execute(run_id, {
        "request_id": request["id"], "reason": "补充明确目标", "value": {"reply": clarification},
    })
    assert row["status"] == "waiting_input" and service.request(run_id)["kind"] == "proposal_confirm"
    board = service.store.board(run_id)
    goal, = board.deliberation.problem.goals
    assert goal.text == goal.quote == clarification
    assert goal.source_ids[0].startswith("DEC-")
    assert board.deliberation.problem.version == 2


def test_fabricated_user_quote_is_invalid():
    board = Blackboard(idea=IDEA, frame=FRAME, deliberation=Deliberation())
    answer = exploration.ProblemPerspective(observations=[{
        "category": "hard_constraints", "text": "必须付费", "quote": "必须付费",
        "origin": "user", "source_ids": ["USER-IDEA"],
    }])
    with pytest.raises(ValueError, match="必须是引用来源中的原文"):
        exploration.validate_observations(answer.observations, exploration.source_texts(board))


def test_semantic_merge_retains_both_roles_risks_and_alias(tmp_path, monkeypatch):
    def provider(stage, role, payload):
        fallback = mock_reply(stage, role, payload)
        if stage == "diverge" and role == "user":
            option = copy.deepcopy(fallback["options"][0])
            option["title"] = "由校方人工维护的座位信息表"
            option["approach"] = "管理员通过人工登记来维护查询目录。"
            option["limitations"] = "记录可能滞后到人工发布后。"
            option["assumptions"] = [{
                "statement": "管理员能承担逐日更新。",
                "critical": False, "verification_plan": "询问值班人员并运行一日记录。",
            }]
            return {**fallback, "options": [option]}
        if stage == "semantic_cluster":
            for relation in fallback["relations"]:
                if (relation["left_id"], relation["right_id"]) == ("OPT-001", "OPT-002"):
                    relation.update(
                        relationship="DUPLICATE", rationale="同样由人工维护目录和提供列表查询。",
                        feature_matches=[[1, 1], [2, 2], [3, 3]],
                    )
        return fallback

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run_id, row = start(service)
    assert row["status"] == "waiting_input"
    board = service.store.board(run_id)
    first, alias, integration, manual = board.options
    assert alias.status == "merged" and alias.merged_into == first.id
    assert first.id in board.shortlist and alias.id not in board.shortlist
    assert {integration.id, manual.id} <= set(board.shortlist)
    assert {claim.author for claim in board.claims if claim.id in first.claim_ids} == {"pm", "user"}
    assert [a.statement for a in first.assumptions][-1] == "管理员能承担逐日更新。"
    assert alias.limitations in first.inherited_limitations
    assert board.deliberation.divergence_quality.distinct_count == 3


def test_duplicate_relation_requires_matching_all_features(tmp_path):
    service = Service(tmp_path)
    run_id, _ = start(service)
    board = service.store.board(run_id)
    options = {item.id: item for item in board.options}
    relation = semantic.SemanticReview(relations=[{
        "left_id": "OPT-001", "right_id": "OPT-003", "relationship": "DUPLICATE",
        "rationale": "仅对应一项", "feature_matches": [[1, 1]],
    }])
    options["OPT-003"].exploration_choices = options["OPT-001"].exploration_choices.copy()
    with pytest.raises(ValueError, match="所有功能必须一一对应"):
        semantic.validate_review(options, [("OPT-001", "OPT-003")], relation)


@pytest.mark.parametrize("covers_user", [True, False], ids=["restore-checkpoint", "keep-stop"])
def test_recheck_saved_goal_coverage_respects_requirement_authority(tmp_path, monkeypatch, covers_user):
    def provider(stage, role, payload):
        reply = mock_reply(stage, role, payload)
        if stage == "problem_definition":
            reply["observations"].append({
                "category": "goals", "text": "可考虑兼顾运营人员的内容维护。",
                "origin": "inference", "source_ids": ["VIEW-pm"],
            })
        if stage == "diverge":
            optional = {goal["id"] for goal in payload["problem"]["goals"] if goal["origin"] == "inference"}
            excluded = optional if covers_user else {goal["id"] for goal in payload["problem"]["goals"]}
            for option in reply["options"]:
                option["addressed_problem_ids"] = [ref for ref in option["addressed_problem_ids"] if ref not in excluded]
        return reply

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    with monkeypatch.context() as previous_version:
        previous_version.setattr(exploration, "core_goals", lambda board: board.deliberation.problem.goals)
        run_id, stopped = start(service, max_supplement_rounds=0)
    old = service.store.board(run_id)
    assert stopped["stage"] == "divergence_gate"
    assert old.deliberation.convergence.status == "STAGNATED"
    assert service.can_recheck_coverage(stopped, old) is covers_user
    if not covers_user:
        with pytest.raises(ValueError, match="已结束"):
            service.execute(run_id)
        return

    before = len(service.store.call_log(run_id))
    resumed = service.execute(run_id)
    assert resumed["status"] == "waiting_input"
    assert service.request(run_id)["kind"] == "proposal_confirm"
    board = service.store.board(run_id)
    assert not board.stop_reason and not board.deliberation.divergence_quality.missing_problem_ids
    inferred = next(item for item in board.deliberation.problem.goals if item.origin == "inference")
    assert inferred.text in board.proposal.sections["自主推断的需求"]
    calls = service.store.call_log(run_id)[before:]
    assert calls and not any(call["task"].startswith(("diverge:", "synthesize:", "supplement_divergence:"))
                             for call in calls)


@pytest.mark.parametrize("extra", [{}, {"round": 99}], ids=["schema", "echoed-round"])
def test_uncovered_goal_uses_one_targeted_supplement(tmp_path, monkeypatch, extra):
    requests = []

    def provider(stage, role, payload):
        requests.append((stage, role))
        fallback = mock_reply(stage, role, payload)
        if stage == "diverge":
            return {"options": [], "note": "这一角色没有可行方向。"} if role != "pm" else {
                **fallback, "options": [dict(fallback["options"][0], addressed_problem_ids=[])],
            }
        if stage == "supplement_divergence":
            assert payload["quality"]["missing_problem_ids"] == [payload["problem"]["goals"][0]["id"]]
            option = mock_reply("diverge", "devil", payload)["options"][0]
            option.update(
                title="按时段登记可用教室", approach="人工按教学楼和开放时段登记可用教室。",
                features=["按开放时段登记", "查询近期空闲教室"],
            )
            return {"fusions": [{
                "kind": "new", "parent_option_ids": [], "option": option,
                "reason": "覆盖减少寻找空座时间的核心目标，并保留人工维护边界。",
            }], **extra}
        return fallback

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run_id, row = start(service, min_distinct_options=2, max_supplement_rounds=1)
    assert row["status"] == "waiting_input"
    ledger = service.store.board(run_id).deliberation
    assert ledger.supplement_round == 1
    assert not ledger.divergence_quality.missing_problem_ids
    assert ledger.divergence_quality.new_contributions == 1
    assert [role for stage, role in requests if stage == "supplement_divergence"] == ["user"]
    assert sum(stage == "diverge" for stage, _ in requests) == 4
    board = service.store.board(run_id)
    selected = next(item for item in board.options if item.id == board.proposal.option_id)
    assert ledger.problem.goals[0].id in selected.addressed_problem_ids


def test_pair_labeled_complementary_is_used_in_second_divergence(tmp_path, monkeypatch):
    def provider(stage, role, payload):
        fallback = mock_reply(stage, role, payload)
        if stage == "semantic_cluster":
            for row in fallback["relations"]:
                if (row["left_id"], row["right_id"]) == ("OPT-001", "OPT-003"):
                    row.update(relationship="COMPLEMENTARY", rationale="目录可以在无结果时接入人工问询。")
        if stage == "synthesize":
            assert payload["relations"][0]["relationship"] == "COMPLEMENTARY"
            option = mock_reply("diverge", "pm", payload)["options"][0]
            option.update(
                title="目录与求助", approach="自助目录覆盖常见场景，查询结果为空时转人工求助。",
                features=["自助目录筛选", "查询无结果时向管理员求助"],
            )
            return {"fusions": [{
                "kind": "combine", "parent_option_ids": ["OPT-001", "OPT-003"],
                "option": option, "reason": "目录覆盖日常，人工路径处理目录未覆盖的情况。",
            }]}
        return fallback

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run_id, row = start(service)
    assert row["status"] == "waiting_input"
    board = service.store.board(run_id)
    combined = board.options[-1]
    assert combined.parent_option_ids == ["OPT-001", "OPT-003"]
    parents = [item for item in board.options if item.id in combined.parent_option_ids]
    assert {ref for item in parents for ref in item.claim_ids} <= set(combined.claim_ids)
    assert any(
        event.type == "COMBINE" and event.option_id == combined.id for event in board.deliberation.events
    )


def test_pareto_and_reassessment_use_real_evidence_and_leave_unknown_scores(tmp_path, monkeypatch):
    from assignment1 import trade_study

    calls = []

    def provider(stage, role, payload):
        result = mock_reply(stage, role, payload)
        if stage == "score" and role in {"pm", "tech"}:
            for item in result["assessments"]:
                if item["option_id"] == "OPT-001":
                    item["scores"]["value"] = 2 if role == "pm" else 5
        if stage == "score_feedback":
            calls.append((role, [item["id"] for item in payload["options"]]))
            if role == "pm":
                result["options"][0]["assessment"]["scores"]["value"] = 5
                result["options"][0]["basis_quote"] = "未登记的设计细节"
            if role == "tech":
                change = result["options"][0]
                change["assessment"]["scores"]["value"] = 4
                change["basis_quote"] = payload["options"][0]["approach"]
                change["reason"] = "人工维护限制了目录覆盖频率，调低价值估算。"
        return result

    monkeypatch.setattr("integration.models.mock_reply", provider)
    service = Service(tmp_path)
    run_id, row = start(service)
    assert row["status"] == "waiting_input"
    board = service.store.board(run_id)
    ledger = board.deliberation
    assert set(role for role, _ in calls) == {"pm", "tech"}
    assert all(ids == ["OPT-001"] for _, ids in calls)
    assert ledger.score_round == 2 and ledger.dominated_by["OPT-003"] == ["OPT-001"]
    assert not any(row.role == "pm" for row in ledger.score_changes)
    assert any("保留对应候选的已校验评分" in row["detail"] for row in service.store.activities(run_id))
    assert "OPT-002" not in ledger.dominated_by
    assert ledger.score_summaries["OPT-002"].dimensions["feasibility"].mean is None
    change = next(row for row in ledger.score_changes if row.role == "tech")
    assert change.changed_dimensions == ["value"] and change.before.scores.value == 5
    assert change.after.scores.value == 4 and change.option_version == change.prior_version == 1
    current = next(item for item in board.options if item.id == "OPT-001")
    unaudited = trade_study.ReassessmentBatch(options=[{
        "assessment": change.before, "reason": "其他角色给了不同分数。",
    }])
    with pytest.raises(ValueError, match="需要当前设计细节"):
        trade_study.validate_reassessment(board, "tech", [current], unaudited)


def test_autonomous_intake_reaches_plan_without_front_questions(tmp_path):
    """自主需求入口：一句话即可跑通，首次人工请求是末端方案确认，而非前置范围澄清。"""
    service = Service(tmp_path)
    run_id = service.create(
        "工具", RunConfig(workflow_mode="full", decision_policy=False, autonomous_intake=True), None,
    )
    row = service.execute(run_id)
    assert row["status"] == "waiting_input"
    request = service.request(run_id)
    assert request["kind"] == "proposal_confirm"
    board = service.store.board(run_id)
    ledger = board.deliberation
    assert not ledger.deferred_confirmations or all(
        item["kind"] in {"scope", "risk"} for item in ledger.deferred_confirmations
    )
    defaulted = [item for item in ledger.deferred_confirmations if item["kind"] == "scope"]
    assert len(defaulted) == 1
    assert defaulted[0]["default"]
    decision = next(
        item for item in board.decisions
        if item.id == defaulted[0]["decision_id"]
    )
    assert decision.value["accepted_default"] is True
    assert decision.value["autonomous"] is True
    assert decision.actor == "orchestrator"
    assert any(
        goal.quote == defaulted[0]["default"] and decision.id in goal.source_ids
        for goal in ledger.problem.goals
    )
    assert not ledger.problem_question
    payload = request["payload"]
    assert payload["deferred_confirmations"] == ledger.deferred_confirmations


def test_autonomous_intake_is_opt_in_so_legacy_clarification_still_applies(tmp_path):
    service = Service(tmp_path)
    run_id, pending = start(service, "工具", None)
    assert pending["status"] == "waiting_input"
    assert service.request(run_id)["kind"] == "design_clarify"
