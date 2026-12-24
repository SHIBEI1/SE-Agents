from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from assignment1 import exploration, negotiation, semantic, strategies
from assignment1.argumentation import move_objection
from assignment1.options import (
    Feasibility,
    Synthesis,
    apply_feasibility,
    constraints,
    core,
    fuse,
    validate_feasibility,
    validate_fusion,
)
from integration.models import ModelInvalidOutput, ModelRunner
from integration.schemas import Blackboard, Divergence, Role


def problem_context(board: Blackboard) -> dict:
    payload = {"sources": exploration.source_texts(board), "frame": board.frame.model_dump()}
    if board.design_reference:
        payload["规格使用方式"] = (
            "USER-DESIGN-SPEC 是用户上传的参考规格。结合当前想法使用，以用户最新明确的决定为准。"
        )
    return payload


def problem_view(board: Blackboard, role: Role, model: ModelRunner) -> exploration.ProblemPerspective:
    payload = problem_context(board)
    sources = payload["sources"]

    def check(view: exploration.ProblemPerspective) -> None:
        if not exploration.ground_observations(view.observations, sources):
            raise ValueError("问题探索至少需要一条可登记的观察。")

    view = model.run(
        "problem_explore", role, payload,
        exploration.ProblemPerspective, check,
    )
    return view.model_copy(update={
        "observations": exploration.ground_observations(view.observations, sources),
    })


def define_problem(board: Blackboard, model: ModelRunner) -> None:
    ledger = board.deliberation
    payload = {
        **problem_context(board),
        "role_views": {
            f"VIEW-{role}": {
                "observations": [item.model_dump() for item in observations],
                "ambiguity": ledger.problem_ambiguity.get(role),
            } for role, observations in ledger.problem_views.items()
        },
    }
    sources = payload["sources"]
    views = payload["role_views"].keys()

    def grounded(value: exploration.ProblemDefinition) -> exploration.ProblemDefinition:
        return value.model_copy(update={
            "observations": exploration.ground_observations(value.observations, sources, views),
        })

    draft = model.run(
        "problem_definition", "pm", payload, exploration.ProblemDefinition,
        lambda value: exploration.validate_definition(board, grounded(value)),
    )
    exploration.record_definition(board, grounded(draft))


def validate_divergence(board: Blackboard, reply: Divergence) -> None:
    for item in reply.options:
        exploration.validate_option(board, exploration.grounded_option(board, item))


def grounded_divergence(board: Blackboard, reply: Divergence) -> Divergence:
    return reply.model_copy(update={
        "options": [exploration.grounded_option(board, item) for item in reply.options],
    })


def exploration_context(board: Blackboard) -> dict:
    if not board.deliberation or not board.deliberation.problem:
        return {}
    problem = board.deliberation.problem.model_dump()
    clarification = exploration.current_clarification(board)
    fields = {"id", "text", "origin"}
    for key, value in problem.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            problem[key] = [{name: row[name] for name in fields} for row in value]
    return {
        "problem": problem,
        "problem_items": exploration.problem_items(board),
        "core_goal_ids": [item.id for item in exploration.core_goals(board)],
        "dimensions": [item.model_dump() for item in board.deliberation.exploration_dimensions],
        "basis_for_remaining_choices": board.deliberation.problem_ambiguity,
        **({"confirmed_scope": clarification.value["reply"]} if clarification else {}),
    }


def synthesize(board: Blackboard, model: ModelRunner) -> None:
    if board.deliberation.funnel_state:
        raise ValueError("人工筛选后禁止融合或补充方向")
    advanced = bool(board.deliberation.problem)
    if advanced:
        semantic.merge_identical(board)
    options = [item for item in board.options if item.status not in {"merged", "superseded"}]
    if len(options) < 2 and not advanced:
        return
    related = {item.id for item in options}
    allocation = strategies.register_secondary(board, "synthesize") if advanced else None
    payload = {
        "idea": board.idea, "goal": board.frame.goal, "constraints": board.frame.constraints,
        "options": [
            item.model_dump(include={
                "id", "title", "approach", "features", "limitations", "exploration_choices",
                    "addressed_problem_ids", "validation_plan",
            }, exclude_none=True) for item in options
        ],
        "relations": [
            row.model_dump(exclude={"feature_matches"})
            for row in semantic.current_relations(board).values()
            if {row.left_id, row.right_id} <= related and row.relationship not in {"DISTINCT", "DUPLICATE"}
        ],
    }
    if allocation:
        payload.update(
            problem_items=exploration.problem_items(board),
            dimensions=[item.model_dump() for item in board.deliberation.exploration_dimensions],
            **strategies.request_context(allocation),
        )
    try:
        result = model.run(
            "synthesize", allocation.role if allocation else "tech", payload,
            Synthesis, None if model.config.uses_practical_review else lambda reply: validate_synthesis(board, reply),
        )
    except ModelInvalidOutput:
        if not advanced:
            raise
        # The original candidates still need to pass feasibility and coverage checks.
        return
    if model.config.uses_practical_review:
        accepted = []
        for proposal in result.fusions:
            try:
                validate_synthesis(board, Synthesis(fusions=[*accepted, proposal]))
            except ValueError as exc:
                model.store.activity(
                    model.run_id, f"合并建议未采用，保留已有候选并继续约束与覆盖检查：{exc}",
                )
            else:
                accepted.append(proposal)
        result = Synthesis(fusions=accepted)
    fuse(board, result, role=allocation.role if allocation else "tech")


def validate_synthesis(board: Blackboard, reply: Synthesis) -> None:
    validate_fusion(board, reply)
    for proposal in reply.fusions:
        exploration.validate_option(board, proposal.option)


def supplement(board: Blackboard, model: ModelRunner) -> None:
    if board.deliberation.funnel_state:
        raise ValueError("人工筛选后禁止融合或补充方向")
    ledger = board.deliberation
    quality = ledger.divergence_quality
    allocation = strategies.register_secondary(board, "supplement_divergence")
    role = allocation.role
    payload = {
        **exploration_context(board), "quality": quality.model_dump(),
        **strategies.request_context(allocation),
        "options": [
            item.model_dump(include={"id", "title", "approach", "features", "elimination_reason",
                                      "status", "exploration_choices", "addressed_problem_ids"})
            for item in board.options if item.status not in {"merged", "superseded"}
        ],
        "round": ledger.supplement_round + 1,
    }
    reply = model.run(
        "supplement_divergence", role, payload, Synthesis,
        lambda value: validate_synthesis(board, value),
    )
    offset = len(board.options)
    fuse(board, reply, role=role)
    ledger.last_supplement_ids = [item.id for item in board.options[offset:]]
    ledger.supplement_round += 1


def assess_feasibility(board: Blackboard, model: ModelRunner) -> None:
    required = constraints(board)
    options = [
        item for item in board.options if not item.hard_constraint_results
        and (not board.deliberation.funnel_state or item.id in board.deliberation.funnel_state.active_candidates)
        and item.status not in {"merged", "superseded"}
    ]
    if not required or not options:
        return
    size = max(1, 12 // len(required)) if board.deliberation.problem else len(options)
    for start in range(0, len(options), size):
        batch = options[start:start + size]
        refs = {item.id for item in batch}
        evidence_ids = {ref for o in batch for a in o.assumptions for ref in a.evidence_ids} | {
            issue.evidence_id for issue in board.objections if issue.option_id in refs and issue.evidence_id
        }
        versions = {(o.id, o.version) for o in batch}
        evidence_ids.update(e.id for e in board.evidence if e.constraint_id in required
                            and (e.option_id, e.option_version) in versions)
        payload = {
            "goal": board.frame.goal, "constraints": required,
            "options": [
                item.model_dump(include={
                    "id", "version", "title", "approach", "features", "limitations", "assumptions",
                }) for item in batch
            ],
            "evidence": [e.model_dump() for e in board.evidence if e.id in evidence_ids],
        }
        reply = model.run(
            "feasibility_gate", "tech", payload, Feasibility,
            lambda value: validate_feasibility(board, batch, value),
        )
        apply_feasibility(board, batch, reply)


def independent_calls(model: ModelRunner, jobs, call):
    """Run independent model work concurrently; apply board changes in caller order."""
    if model.config.uses_practical_review:
        with ThreadPoolExecutor(max_workers=model.config.concurrency) as pool:
            replies = list(pool.map(call, jobs))
        yield from zip(jobs, replies)
    else:
        for job in jobs:
            yield job, call(job)


def respond(
    board: Blackboard, model: ModelRunner, *, only: set[str] | None = None,
) -> None:
    pending = negotiation.pending(
        board, include_minor=board.deliberation.negotiation_round == 1, only=only,
    )
    jobs = []
    for option in board.options:
        batches = defaultdict(list)
        for issue in pending.get(option.id, []):
            batches[issue.assigned_to or negotiation.author(board, option)].append(issue)
        jobs.extend((option, batch) for batch in batches.values())

    def request(job):
        option, issues = job
        return model.run(
            "respond", issues[0].assigned_to or negotiation.author(board, option), negotiation.context(board, option, issues),
            negotiation.Responses, lambda reply: negotiation.grounded_responses(option, issues, reply),
        )

    for (option, issues), result in independent_calls(model, jobs, request):
        supported = negotiation.grounded_responses(option, issues, result)
        if issues[0].assigned_to and len({i.assigned_to for i in pending[option.id]}) > 1:
            supported = supported.model_copy(update={"revision": None})
        if supported.revision:
            try:
                exploration.validate_option(board, supported.revision)
            except ValueError:
                # Keep the proposal and request a complete revision with valid references.
                supported = supported.model_copy(update={"revision": None})
        refs = {row.issue_id for row in supported.responses}
        negotiation.record_responses(board, option, [issue for issue in issues if issue.id in refs], supported)


def prepare_revisions(board: Blackboard, model: ModelRunner) -> None:
    ledger = board.deliberation
    jobs = [option for option in board.options if option.id not in ledger.pending_revisions
            and option.id in ledger.pending_revision_requests]

    def request(option):
        requested = ledger.pending_revision_requests[option.id]
        issues = [item for item in board.objections if item.id in requested]
        payload = negotiation.context(board, option, issues)
        if ledger.funnel_state and ledger.funnel_state.scope_frozen and "editable_fields" in payload:
            payload["editable_fields"] = [k for k in payload["editable_fields"] if k != "features"]
        if ledger.problem:
            payload["problem_items"] = exploration.problem_items(board)
            payload["exploration_choices"] = {
                dim.id: {choice.id: choice.label for choice in dim.choices}
                for dim in ledger.exploration_dimensions
            }

        def check(reply: negotiation.RevisionDesign) -> None:
            proposed = negotiation.materialize(option, reply, payload.get("editable_fields", []))
            if proposed:
                if not reply.patch and core(proposed) == core(option):
                    raise ValueError("已请求的设计修订需要改变实际机制或功能。")
                grounded = exploration.grounded_option(board, proposed)
                if proposed.addressed_problem_ids and not grounded.addressed_problem_ids:
                    exploration.validate_option(board, proposed)
                exploration.validate_option(board, grounded)

        try:
            answer = model.run(
                "revise_option_design", negotiation.author(board, option),
                payload, negotiation.RevisionDesign, check,
            )
            return negotiation.materialize(option, answer, payload.get("editable_fields", []))
        except ModelInvalidOutput as exc:
            model.store.activity(
                model.run_id, f"{option.id} 的修订未通过校验，保留原方案和异议，交由复核判断。{exc}",
            )
            return None

    for option, answer in independent_calls(model, jobs, request):
        if answer:
            ledger.pending_revisions[option.id] = exploration.grounded_option(board, answer)


def review(board: Blackboard, model: ModelRunner, *, only: set[str] | None = None) -> None:
    known = {row.id: row for row in board.evidence}
    options = {item.id: item for item in board.options}
    groups = defaultdict(list)
    for issue in board.objections:
        if only is not None and issue.option_id not in only:
            continue
        option = options[issue.option_id]
        reviewer = negotiation.reviewer(board, option, issue)
        if reviewer is None or issue.option_version != option.version:
            continue
        attached = negotiation.related_evidence(board, option, issue)
        if issue.status == "awaiting_evidence" and any(
            ref in known and known[ref].judgment == "supported" for ref in attached
        ):
            move_objection(
                board, issue, option, "awaiting_review", "program", "已有登记证据，等待独立复核。",
            )
        if issue.status == "awaiting_review":
            issue.reviewer = reviewer
            groups[(option.id, reviewer)].append(issue)
    jobs = []
    for (identifier, role), issues in groups.items():
        for offset in range(0, len(issues), negotiation.MAX_ISSUES_PER_OPTION):
            jobs.append((options[identifier], role, issues[offset:offset + negotiation.MAX_ISSUES_PER_OPTION]))

    def request(job):
        option, role, batch = job
        return model.run(
            "review_revision", role, negotiation.context(board, option, batch, independent_review=True),
            negotiation.RevisionReview, lambda reply: negotiation.validate_review(board, batch, reply),
        )

    for (option, role, batch), result in independent_calls(model, jobs, request):
        negotiation.update_objections(board, option, batch, role, result)
