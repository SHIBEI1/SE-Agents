from __future__ import annotations

import time
from collections.abc import Sequence

from integration.schemas import (
    Blackboard,
    DiscussionEvent,
    Objection,
    ObjectionTransition,
    Option,
    Role,
)

SUCCESSFULLY_CLOSED = {"resolved", "rejected", "waived", "adjudicated", "deferred"}

TRANSITIONS = {
    "open": {"proposed", "awaiting_evidence", "escalated"},
    "proposed": {"awaiting_evidence", "awaiting_review", "escalated"},
    "awaiting_evidence": {"awaiting_review"},
    "awaiting_review": {"awaiting_evidence", "resolved", "retained", "rejected", "escalated"},
    "retained": {"proposed", "awaiting_review", "escalated"},
    "escalated": {"waived", "awaiting_review"},
    "resolved": {"awaiting_review"},
    "adjudicated": {"awaiting_review"},
    "deferred": {"awaiting_review"},
    "rejected": {"awaiting_review"},
    "waived": {"awaiting_review"},
}


def option_ref(option: Option) -> str:
    return f"{option.id}@v{option.version}"


def contributors(board: Blackboard, option: Option) -> set[Role]:
    return {claim.author for claim in board.claims if claim.id in option.claim_ids}


def record_event(
    board: Blackboard, option: Option, *, author, kind, relation, targets: list[str],
    content: str, rationale: str, evidence_ids: Sequence[str] = (),
) -> DiscussionEvent:
    ledger = board.deliberation
    options = [*board.options, *ledger.option_history]
    target_ids = {"USER-IDEA"} | {item.id for item in options} | {
        option_ref(item) for item in options
    } | {item.id for item in [
        *board.objections, *ledger.objection_history, *board.claims, *ledger.events, *board.decisions,
    ]} | {
        a.id for item in options for a in item.assumptions
    }
    evidence = {item.id for item in board.evidence}
    if option_ref(option) not in target_ids or not set(targets) <= target_ids:
        raise ValueError("讨论事件引用了无效方案版本或论证对象。")
    if not set(evidence_ids) <= evidence:
        raise ValueError("讨论事件引用了不存在的证据。")
    event = DiscussionEvent(
        id=f"EVT-{len(ledger.events) + 1:04}", author=author,
        round_id=ledger.negotiation_round, type=kind, relation=relation, target_ids=targets,
        option_id=option.id, option_version=option.version, content=content, rationale=rationale,
        evidence_ids=list(evidence_ids), created_at=time.time(),
    )
    ledger.events.append(event)
    return event


def move_objection(
    board: Blackboard, issue: Objection, option: Option, status, actor, rationale: str, *,
    reviewer=None, evidence_ids: tuple[str, ...] = (), reconsidering: bool = False,
) -> None:
    internal = (
        actor == "program" and board.deliberation.delegated_decisions
        and ((status == "adjudicated" and issue.decision_owner == "decision_owner"
              and issue.blocking_level == "P1")
             or (status == "deferred" and issue.blocking_level in {"P2", "P3"}))
        and issue.status not in SUCCESSFULLY_CLOSED
    )
    if not internal and status not in TRANSITIONS.get(issue.status, ()):
        raise ValueError(f"{issue.id} 不允许从 {issue.status} 转为 {status}。")
    current = next((item for item in board.options if item.id == option.id), None)
    if current is None or current.version != option.version or option.id != issue.option_id or (
        issue.option_version != option.version and not reconsidering
    ):
        raise ValueError("异议处理必须对应当前复核版本。")
    evidence = {item.id: item for item in board.evidence}
    if not set(evidence_ids) <= evidence.keys():
        raise ValueError("异议流转引用了不存在的证据。")
    if issue.status in SUCCESSFULLY_CLOSED and issue.option_version == option.version:
        new_evidence = set(evidence_ids) - {ref for t in issue.transitions for ref in t.evidence_ids}
        if not new_evidence and not reconsidering:
            raise ValueError("同版已关闭议题需要新证据才能复核。")
    if status in {"resolved", "rejected"}:
        if actor != reviewer or actor in {None, "program", "human", "demo"} or (
            actor in contributors(board, option)
        ) or (
            issue.severity == "major" and actor == "pm"
        ):
            raise ValueError("关闭异议需要原异议方或指定的独立评审。")
        if (not board.deliberation.delegated_decisions
                and issue.kind in {"value", "requirement"} and issue.severity == "major"):
            raise ValueError("重大目标或价值取舍需要实际的人工决定。")
        if issue.kind == "factual":
            assumption = next((a for a in option.assumptions if a.id == issue.assumption_id), None)
            attached = set(assumption.evidence_ids) if assumption else {issue.evidence_id}
            if (
                not evidence_ids
                or not set(evidence_ids) <= attached
                or any(evidence[ref].judgment != "supported" for ref in evidence_ids)
            ):
                raise ValueError("关闭事实异议需要当前假设或异议上已登记的支持性证据。")
    if status == "waived" and (actor not in {"human", "demo"} or issue.blocking_level == "P0"):
        raise ValueError("接受剩余风险需要人工裁决。")
    issue.resolved_round = board.deliberation.negotiation_round if status in SUCCESSFULLY_CLOSED else None
    issue.transitions.append(ObjectionTransition(
        from_status=issue.status, to_status=status, rationale=rationale, actor=actor,
        evidence_ids=list(evidence_ids), option_version=option.version, created_at=time.time(),
    ))
    issue.status = status
    issue.option_version = option.version
