from __future__ import annotations

from pydantic import Field

from assignment1 import decision_policy
from assignment1.convergence import assumption_pending, constraint_pending, unresolved
from assignment1.deliberation import rankings
from assignment1.exploration import core_goals, source_texts
from assignment1.options import constraints
from assignment1.scope_contract import (
    excluded_dependencies,
    exclusions,
    spec_sections,
    unresolved_conditions,
    validate_ruling_requirements,
    validate_ruling_text,
)
from integration.planning import (
    DesignSpecification,
    SpecificationDecisionContext,
    fingerprint,
    validate_baseline,
    validate_plan,
    validate_spec,
)
from integration.schemas import (
    Blackboard,
    Decision,
    DesignDecision,
    Objection,
    Option,
    Record,
    RequirementLink,
    RequirementTrace,
    RunConfig,
    digest,
)


class RequirementSources(Record):
    links: list[RequirementLink] = Field(min_length=1, max_length=32)


def record_selection(
    board: Blackboard, option: Option, selection: Decision, config: RunConfig,
) -> None:
    related = [o for o in board.objections if o.option_id == option.id]
    scores = {row["option_id"]: row for row in rankings(board, config.weights)}
    previous = board.deliberation.design_decisions
    for item in previous:
        if item.status == "proposed":
            item.status = "superseded"
    missing_checks = constraint_pending(board, option)
    missing_assumptions = assumption_pending(board, option)
    pending = [
        f"{ref} 待核查 {text}" for ref, text in constraints(board).items() if ref in missing_checks
    ] + [
        f"{item.id} 待核查 {item.statement}。验证方案 {item.verification_plan}"
        for item in option.assumptions if item.id in missing_assumptions
    ]
    risks = [f"{issue.id} {issue.reason}" for issue in unresolved(board, option)]
    final_decisions = {item.decision_id for item in related if item.decision_id}
    tradeoffs = [
        item.value["choice"] for item in board.decisions
        if item.id in final_decisions and "choice" in item.value
    ]
    dominated = board.deliberation.dominated_by
    previous.append(DesignDecision(
        id=f"ADR-{len(previous) + 1:03}", title=option.title, context=board.frame.goal,
        considered_options={item.id: item.version for item in board.options},
        selected_option=option.id, option_version=option.version, rationale=selection.reason,
        rejected_options={
            item.id: item.elimination_reason or (
                f"多目标评分被 {'、'.join(dominated[item.id])} 帕累托支配。"
                if item.id in dominated else
                f"本轮比较未选用，综合评分 {scores[item.id]['score']}。"
                if item.id in scores and scores[item.id]["score"] is not None
                else "本轮比较未选用，资料不足或未纳入评分。"
            ) for item in board.options if item.id != option.id
        },
        tradeoffs=tradeoffs, source_claim_ids=option.claim_ids.copy(),
        objection_ids=[item.id for item in related],
        evidence_ids=sorted({ref for a in option.assumptions for ref in a.evidence_ids} | {
            item.evidence_id for item in related if item.evidence_id
        }),
        consequences=[option.approach, *option.features, option.limitations],
        remaining_risks=[*pending, *risks, *[
            f"{item.id} 人工裁决后保留风险：{item.reason}" for item in related
            if item.status == "waived"
        ]],
        version=board.deliberation.generation,
    ))
    review_backed_decisions(board, option, related)
    record_human_tradeoffs(board, option)
    if decision_policy.enabled(board):
        link_adjudications(board, option)


def link_adjudications(board: Blackboard, option: Option) -> None:
    record = next(item for item in reversed(board.deliberation.design_decisions)
                  if item.selected_option == option.id and item.option_version == option.version
                  and item.status != "superseded")
    for decision in decision_policy.current_decisions(board, option):
        if decision.id in record.source_decision_ids:
            continue
        value = decision.value
        record.source_decision_ids.append(decision.id)
        record.evidence_ids = sorted(set(record.evidence_ids) | set(value["evidence_ids"]))
        record.affected_roles = sorted(set(record.affected_roles) | set(value["affected_roles"]))
        record.tradeoffs.append(f"{decision.id} {decision.reason}")
        record.remaining_risks.extend(
            f"{ref} 保留风险或意见：{risk}" for ref, risk in value["accepted_risks"].items()
        )


def human_tradeoffs(board: Blackboard, option: Option) -> list[tuple[Objection, Decision]]:
    decisions = {item.id: item for item in board.decisions
                 if item.kind == "resolve" and item.actor in {"human", "demo"}}
    return [
        (issue, decision)
        for issue in board.objections
        if issue.option_id == option.id and issue.option_version == option.version
        and issue.kind in {"value", "requirement"} and issue.severity == "major"
        and issue.status == "waived" and issue.transitions
        and issue.transitions[-1].option_version == option.version
        and (decision := decisions.get(issue.decision_id))
        and decision.value.get("issue_id") == issue.id and decision.value.get("choice")
        and decision.value.get("option_version", option.version) == option.version
        and decision.value.get("option_id", option.id) == option.id
    ]


def record_human_tradeoffs(board: Blackboard, option: Option) -> None:
    ledger = board.deliberation
    for issue, decision in human_tradeoffs(board, option):
        if any(
            decision.id in item.source_decision_ids and item.option_version == option.version
            and item.selected_option == option.id and item.status == "approved"
            for item in ledger.design_decisions
        ):
            continue
        ledger.design_decisions.append(DesignDecision(
            id=f"ADR-{len(ledger.design_decisions) + 1:03}", title=f"落实 {issue.id} 的人工裁决",
            context=issue.reason, considered_options={option.id: option.version},
            selected_option=option.id, option_version=option.version, rejected_options={},
            rationale=decision.reason, source_claim_ids=option.claim_ids.copy(),
            source_decision_ids=[decision.id], objection_ids=[issue.id], evidence_ids=[],
            consequences=[decision.value["choice"]], remaining_risks=[issue.reason],
            version=ledger.generation,
        ))


def review_backed_decisions(board: Blackboard, option: Option, related: list) -> None:
    ledger = board.deliberation
    if not option.change_reason:
        return
    for issue in related:
        if (
            issue.severity != "major" or issue.kind not in {"technical", "resource", "tradeoff"}
            or issue.status != "resolved" or issue.option_version != option.version
            or not issue.transitions
        ):
            continue
        response = next((
            event for event in reversed(ledger.events) if event.relation == "responds_to"
            and issue.id in event.target_ids and event.option_id == option.id
            and event.option_version in {option.version, option.version - 1}
        ), None)
        if response is None:
            continue
        transition = issue.transitions[-1]
        ledger.design_decisions.append(DesignDecision(
            id=f"ADR-{len(ledger.design_decisions) + 1:03}", title=f"落实 {issue.id} 的复核结果",
            context=issue.reason, considered_options={option.id: option.version},
            selected_option=option.id, option_version=option.version, rejected_options={},
            rationale=transition.rationale, tradeoffs=[response.content],
            source_claim_ids=option.claim_ids.copy(), objection_ids=[issue.id],
            evidence_ids=list(transition.evidence_ids), consequences=[option.change_reason],
            version=ledger.generation,
        ))


def approved_decisions(board: Blackboard) -> list[DesignDecision]:
    if not board.deliberation or not board.proposal:
        return []
    selected = next((item for item in board.options if item.id == board.proposal.option_id), None)
    if selected is None:
        return []
    return [
        item for item in board.deliberation.design_decisions if item.status == "approved"
        and item.selected_option == selected.id and item.option_version == selected.version
    ]


def approved_rulings(board: Blackboard) -> dict[str, str]:
    decisions = approved_decisions(board)
    if not decisions:
        return {}
    option = next(item for item in board.options if item.id == board.proposal.option_id)
    choices = {decision.id: decision.value["choice"] for _, decision in human_tradeoffs(board, option)}
    return {item.id: choices[ref] for item in decisions for ref in item.source_decision_ids if ref in choices}


def validate_ruling_links(
    board: Blackboard, spec: DesignSpecification, links: list[RequirementLink],
) -> None:
    for adr, choice in approved_rulings(board).items():
        bound = {row.requirement_id for row in links if adr in row.source_ids}
        validate_ruling_text(adr, choice, spec_sections(spec))
        validate_ruling_requirements(adr, choice, (item for item in spec.requirements if item.id in bound))


def specification_context(board: Blackboard) -> dict:
    if not board.deliberation:
        return {}
    decisions = approved_decisions(board)
    option = next((o for o in board.options if board.proposal and o.id == board.proposal.option_id), None)
    if option is None or not decisions:
        raise ValueError("生成规格前必须确认当前方案版本及其设计决策。")
    issue_ids = {ref for item in decisions for ref in item.objection_ids}
    evidence_ids = {ref for item in decisions for ref in item.evidence_ids}
    rulings = human_tradeoffs(board, option)
    conditions = unresolved_conditions(board)
    if rulings:
        # Keep the risk when a user has ruled. Earlier suggested fixes can conflict with the ruling.
        for issue in unresolved(board, option):
            conditions[issue.id] = issue.reason
    if f := board.deliberation.funnel_state:
        option = option.model_copy(update={"features": f.required_features})
        decisions = [d.model_copy(update={
            "considered_options": {option.id: option.version}, "rejected_options": {},
            "consequences": f.required_features,
        }) for d in decisions]
    return {
        "已确认问题框定": board.frame.model_dump(),
        "结构化问题定义": board.deliberation.problem.model_dump()
        if board.deliberation.problem else None,
        "明确排除的范围": [
            item.model_dump() for item in board.deliberation.problem.non_goals if item.origin == "user"
        ] if board.deliberation.problem else [],
        "MVP 排除功能": exclusions(board),
        "禁止的强制依赖": excluded_dependencies(board),
        "待验证条件": conditions,
        "候选方案及版本": option.model_dump(),
        "已确认设计决策": [item.model_dump() for item in decisions],
        **({"重大裁决落实规则": "在必需需求与其验收标准中逐条写明裁决原文的触发条件、处理行为和退路。"
                              "规格概述、模块和接口不得添加相反行为。"}
           if rulings else {}),
        **({"当前方案的人工裁决": [
            {"decision_id": decision.id, "issue_id": issue.id, "option_version": issue.option_version,
             "choice": decision.value["choice"]}
            for issue, decision in rulings
        ]} if rulings else {}),
        "硬约束原文": constraints(board),
        **({"内部裁决": [item.model_dump() for item in decision_policy.current_decisions(board, option)],
            "产品可执行状态": decision_snapshot(board, option).model_dump()}
           if decision_policy.enabled(board) else {}),
        "关联异议": [
            item.model_dump(exclude={"transitions", "action"} if rulings else {"transitions"})
            for item in board.objections
            if item.id in issue_ids
        ],
        "关联证据": [item.model_dump() for item in board.evidence if item.id in evidence_ids],
        "收敛结果": board.deliberation.convergence.model_dump(),
    }


def proposal_for_specification(board: Blackboard, context: dict) -> dict:
    proposal = board.proposal.model_dump()
    if context.get("当前方案的人工裁决"):
        # The structured inputs already contain the current issues, conditions and decisions.
        proposal["sections"].pop("未决问题与分歧", None)
        proposal["sections"].pop("讨论中的取舍", None)
    return proposal


def user_sources(board: Blackboard) -> dict[str, str]:
    return source_texts(board)


def frozen_links(board, spec):
    """A single approved option and a bijective frozen scope need no semantic matching."""
    from assignment1 import funnel

    decisions = approved_decisions(board)
    if not funnel.state(board) or len(decisions) != 1 or approved_rulings(board):
        return None
    expected = funnel.context(board).get("requirements")
    if expected != {r.id: r.description for r in spec.requirements}:
        raise ValueError("冻结功能与需求映射不一致")
    return RequirementSources(links=[
        RequirementLink(requirement_id=r.id, source_ids=["USER-IDEA", decisions[0].id],
                        rationale=f"原始目标经方案选择与范围确认，冻结为「{r.description}」。")
        for r in spec.requirements
    ])


def validate_trace(
    board: Blackboard, spec: DesignSpecification, reply: RequirementSources,
) -> None:
    validate_spec(spec)
    if board.proposal and not any(
        option.id == board.proposal.option_id and board.proposal.option_version in {None, option.version}
        for option in board.options
    ):
        raise ValueError("方案版本已失效")
    required = {item.id for item in spec.requirements}
    linked = [item.requirement_id for item in reply.links]
    if set(linked) != required or len(linked) != len(required):
        raise ValueError("每条正式需求必须有且仅有一条追踪映射。")
    approved = approved_decisions(board)
    decisions = {item.id for item in approved}
    if len(decisions) != len(approved):
        raise ValueError("已批准的设计决策编号重复")
    for item in approved:
        for refs, records in (
            (item.source_claim_ids, board.claims), (item.source_decision_ids, board.decisions),
            (item.evidence_ids, board.evidence),
            (item.objection_ids, [*board.objections, *board.deliberation.objection_history]),
        ):
            if set(refs) - {record.id for record in records}:
                raise ValueError(f"{item.id} 存在无法解析的决策来源")
    allowed = decisions | user_sources(board).keys()
    used = set()
    for item in reply.links:
        refs = set(item.source_ids)
        if not refs <= allowed or len(refs) != len(item.source_ids):
            raise ValueError(f"{item.requirement_id} 引用了不存在、过期或重复的需求来源。")
        used.update(refs)
    if not decisions <= used:
        raise ValueError(f"每项已确认的设计决策必须关联至少一条需求。缺失编号：{sorted(decisions - used)}")
    validate_ruling_links(board, spec, reply.links)


def source_hash(board, links):
    return digest({
        "sources": user_sources(board),
        "links": [item.model_dump() for item in links],
        "proposal": board.proposal.model_dump() if board.proposal else None,
        "signoffs": {key: item.model_dump() for key, item in board.signoffs.items()},
        "decisions": [item.model_dump(exclude={"affected_requirement_ids"})
                      for item in approved_decisions(board)],
        "constraints": constraints(board),
    })


def save_trace(board: Blackboard, spec: DesignSpecification, reply: RequirementSources) -> None:
    validate_trace(board, spec, reply)
    board.deliberation.trace = RequirementTrace(
        source_hash=source_hash(board, reply.links),
        spec_hash=fingerprint(spec), links=reply.links, unresolved_conditions=unresolved_conditions(board),
    )
    for item in approved_decisions(board):
        item.affected_requirement_ids = [
            row.requirement_id for row in reply.links if item.id in row.source_ids
        ]


def verify_baseline_trace(board: Blackboard) -> None:
    if not board.deliberation:
        return
    trace = board.deliberation.trace
    baseline = board.engineering.requirements
    if baseline is None or trace is None or trace.spec_hash != fingerprint(baseline):
        raise ValueError("已确认需求的追踪记录缺失或版本已变化。")
    validate_trace(board, baseline, RequirementSources(links=trace.links))
    if trace.source_hash and trace.source_hash != source_hash(board, trace.links):
        raise ValueError("来源、方案签署版本或需求映射已变化，请重新确认。")
    for item in approved_decisions(board):
        if item.affected_requirement_ids != [
            link.requirement_id for link in trace.links if item.id in link.source_ids
        ]:
            raise ValueError(f"{item.id} 的反向需求引用不一致")


def verify_delivery(board, *, with_plan=False):
    """Check the signed inputs again at decomposition, scheduling and task execution."""
    from assignment1 import funnel

    eng = board.engineering
    if not eng.design or eng.design_approval != fingerprint(eng.design):
        raise ValueError("当前设计规格尚未确认。")
    validate_baseline(eng.requirements, eng.design)
    funnel.validate_spec(board, eng.design)
    if eng.requirements:
        if eng.requirements_approval != fingerprint(eng.requirements):
            raise ValueError("需求基线未确认或已变化")
        verify_baseline_trace(board)
    if board.technical_report:
        known = {r.acceptance_id for r in eng.design.requirements}
        if any(case.acceptance_id not in known for case in board.technical_report.test_cases):
            raise ValueError("技术报告用例引用了不存在的验收条件")
    if funnel.state(board):
        from assignment1.scope_repair import validate_outputs
        validate_outputs(board, with_plan=with_plan)
    if with_plan:
        validate_plan(eng.plan, eng.design)
        if funnel.state(board):
            funnel.validate_text(board, [
                (t.id, "。".join([t.title, *t.done_criteria, *t.deliverables,
                                *(v for case in t.test_cases for v in (case.given, case.when, case.then))]))
                for t in eng.plan.tasks
            ])


def retain_uncertainties(board: Blackboard, spec: DesignSpecification) -> DesignSpecification:
    decisions = approved_decisions(board)
    if not decisions:
        return spec
    if decision_policy.enabled(board):
        option = next(item for item in board.options if item.id == board.proposal.option_id)
        spec = spec.model_copy(update={"decision_context": decision_snapshot(board, option)})
    risks = list(dict.fromkeys(r for item in decisions for r in item.remaining_risks))
    if not risks:
        return spec
    prefix = "讨论中尚未解决的约束、假设或剩余风险"
    text = f"{prefix}：{'；'.join(risks)}"
    if len(text) > 1200:
        text = text[:1160] + "…详见 Blackboard 中的设计决策记录。"
    assumptions = [value for value in spec.assumptions if not value.startswith(prefix)]
    if len(assumptions) == 16:
        text = f"{prefix}：详见 Blackboard 中的设计决策记录。{text[len(prefix) + 1:1130]}"
        assumptions[-1] = assumptions[-1][:1100] + "。" + text[:90]
    else:
        assumptions.append(text)
    return DesignSpecification.model_validate({**spec.model_dump(), "assumptions": assumptions})


def decision_snapshot(board: Blackboard, option: Option) -> SpecificationDecisionContext:
    ledger = board.deliberation
    problem = ledger.problem
    records = decision_policy.current_decisions(board, option)
    entries = [problem.problem_statement, *problem.goals, *problem.stakeholders, *problem.scenarios,
               *problem.hard_constraints, *problem.soft_constraints, *problem.non_goals,
               *problem.preferences, *problem.success_criteria]
    conditions = unresolved_conditions(board)
    return SpecificationDecisionContext(
        option_id=option.id, option_version=option.version,
        execution_status="conditional" if ledger.convergence.status == "CONDITIONAL" else "ready",
        user_requirements={item.id: item.text for item in entries if item.origin == "user"},
        inferred_requirements={item.id: item.text for item in entries if item.origin == "inference"},
        inference_reasons={item.id: item.inference_reason for item in entries if item.inference_reason},
        hard_constraints=constraints(board),
        decision_ids=[item.id for item in approved_decisions(board)] + [item.id for item in records]
        + (ledger.funnel_state.decision_refs if ledger.funnel_state else []),
        accepted_risks={ref: risk for item in records for ref, risk in item.value["accepted_risks"].items()},
        verification_conditions=conditions,
    )


def describe_recommendation(board: Blackboard) -> None:
    proposal = board.proposal
    problem = board.deliberation.problem
    option = next(item for item in board.options if item.id == proposal.option_id)
    sections = proposal.sections

    def bullets(values) -> str:
        return "\n".join(f"- {value}" for value in values)

    sections["产品目标"] = bullets(item.text for item in core_goals(board))
    if problem.stakeholders:
        sections["目标用户"] = bullets(item.text for item in problem.stakeholders)
    if problem.scenarios:
        sections["核心场景"] = bullets(item.text for item in problem.scenarios)
    if problem.non_goals:
        sections["首版之外"] = bullets(item.text for item in problem.non_goals)
    if problem.success_criteria:
        sections["验收标准"] = bullets(item.text for item in problem.success_criteria)
    inferred = [item for item in [*problem.goals, *problem.scenarios, *problem.soft_constraints]
                if item.origin == "inference"]
    if inferred:
        sections["自主推断的需求"] = bullets(
            f"{item.text}（{item.inference_reason or '依据用户描述推断'}，可调整）" for item in inferred
        )
    records = decision_policy.current_decisions(board, option)
    if records:
        sections["关键设计取舍"] = bullets(f"{item.id} {item.reason}" for item in records)
        risks = {ref: risk for item in records for ref, risk in item.value["accepted_risks"].items()}
        if risks:
            sections["已接受风险与保留意见"] = bullets(f"{ref} {risk}" for ref, risk in risks.items())
    conditions = unresolved_conditions(board)
    if conditions:
        sections["实施前待验证条件"] = bullets(f"{ref} {text}" for ref, text in conditions.items())
