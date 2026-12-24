from __future__ import annotations

import re
from typing import Literal

from pydantic import Field

from assignment1.argumentation import option_ref, record_event
from integration.schemas import (
    Assumption,
    Blackboard,
    Claim,
    ConstraintCheck,
    Option,
    OptionSeed,
    Record,
    Text,
)


class Fusion(Record):
    parent_option_ids: list[str] = Field(max_length=3)
    option: OptionSeed
    reason: Text
    kind: Literal["combine", "extend", "revise", "new"] = "combine"


class Synthesis(Record):
    fusions: list[Fusion] = Field(max_length=2)


class OptionChecks(Record):
    option_id: str
    option_version: int = Field(ge=1)
    checks: list[ConstraintCheck]


class Feasibility(Record):
    options: list[OptionChecks]


def option_id(board: Blackboard, index: int) -> str:
    return next_id(board, "OPT", index)


def next_id(board: Blackboard, prefix: str, index: int) -> str:
    ledger = board.deliberation
    if ledger and ledger.generation > 1:
        return f"{prefix}-{ledger.generation}-{index:03}"
    return f"{prefix}-{index:03}"


def normalized(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def core(option: OptionSeed) -> tuple:
    return normalized(option.approach), tuple(sorted(map(normalized, option.features)))


def validate_fusion(board: Blackboard, reply: Synthesis) -> None:
    options = {
        item.id: item for item in board.options if item.status not in {"merged", "superseded"}
    }
    minimum = {"combine": 2, "extend": 1, "revise": 1, "new": 0}
    seen = {core(item) for item in board.options}
    feature_sets = {frozenset(normalized(f) for f in item.features) for item in board.options}
    for fusion in reply.fusions:
        refs = set(fusion.parent_option_ids)
        if (
            len(refs) != len(fusion.parent_option_ids) or not refs <= options.keys()
            or len(refs) < minimum[fusion.kind] or (fusion.kind == "new" and refs)
            or (fusion.kind in {"extend", "revise"} and len(refs) != 1)
        ):
            raise ValueError("二次发散需引用与新增类型对应的现有方案。")
        if board.deliberation and board.deliberation.problem and fusion.kind == "combine":
            conflicts = {
                frozenset((item.left_id, item.right_id))
                for item in board.deliberation.semantic_relations if item.relationship == "CONFLICTING"
            }
            if any(pair <= refs for pair in conflicts):
                raise ValueError("已记录为冲突的方案不能直接融合。")
        signature = core(fusion.option)
        features = frozenset(signature[1])
        if signature in seen or (fusion.kind in {"combine", "extend"} and features in feature_sets):
            raise ValueError("融合必须改变功能组合，不能只换标题或重述现有方案。")
        seen.add(signature)
        feature_sets.add(features)


def inherit_assumptions(
    identifier: str, version: int, seeds: list, previous: list[Assumption],
) -> list[Assumption]:
    retained = {(a.statement, a.verification_plan, a.critical): a for a in previous}
    candidate = []
    seen = set()
    for seed in seeds:
        key = (seed.statement, seed.verification_plan, seed.critical)
        if key in seen:
            continue
        seen.add(key)
        if key in retained:
            candidate.append(retained[key].model_copy(deep=True))
            continue
        candidate.append(Assumption(
            statement=seed.statement, critical=seed.critical,
            verification_plan=seed.verification_plan,
            id=f"ASM-{identifier.removeprefix('OPT-')}-v{version}-{len(candidate) + 1}",
            option_id=identifier,
        ))
    return candidate


def fuse(board: Blackboard, reply: Synthesis, *, role="tech") -> None:
    validate_fusion(board, reply)
    options = {item.id: item for item in board.options}
    for fusion in reply.fusions:
        parents = [options[ref] for ref in fusion.parent_option_ids]
        identifier = option_id(board, len(board.options) + 1)
        seed = fusion.option
        assumptions = [*seed.assumptions, *(a for parent in parents for a in parent.assumptions)]
        sources = list(dict.fromkeys(ref for parent in parents for ref in parent.claim_ids))
        option = Option(
            **seed.model_dump(exclude={"assumptions"}),
            id=identifier, claim_ids=sources, version=1, parent_option_ids=fusion.parent_option_ids,
            parent_versions={p.id: p.version for p in parents},
            change_reason=fusion.reason,
            inherited_limitations=list(dict.fromkeys(
                text for item in parents for text in [item.limitations, *item.inherited_limitations]
            )),
            assumptions=inherit_assumptions(identifier, 1, assumptions, []),
        )
        board.options.append(option)
        claim = Claim(
            id=next_id(board, "CLM", len(board.claims) + 1), author=role, option_id=option.id,
            rationale=fusion.reason,
        )
        board.claims.append(claim)
        option.claim_ids.insert(0, claim.id)
        event_types = {
            "combine": ("COMBINE", "combines"), "extend": ("EXTEND", "derives_from"),
            "revise": ("REVISE", "revises"), "new": ("PROPOSE", "derives_from"),
        }
        kind, relation = event_types[fusion.kind]
        record_event(
            board, option, author=role, kind=kind, relation=relation,
            targets=[claim.id, *[option_ref(item) for item in parents], *sources]
            if parents else [claim.id, "USER-IDEA"],
            content=option.approach, rationale=fusion.reason,
        )


def constraints(board: Blackboard) -> dict[str, str]:
    if board.deliberation and board.deliberation.problem:
        return {item.id: item.text for item in board.deliberation.problem.hard_constraints}
    if not board.frame:
        return {}
    raw = board.frame.constraints
    if raw in {"暂无限制", "没有限制", "暂无额外限制", "没有额外限制", "无", "无限制"}:
        return {}
    texts = list(dict.fromkeys(part.strip() for part in re.split(r"[;\n；]", raw) if part.strip()))
    return {f"HC-{i:02}": text for i, text in enumerate(texts, 1)}


def validate_feasibility(board: Blackboard, options: list[Option], reply: Feasibility) -> None:
    known = {item.id: item for item in options}
    ids = [item.option_id for item in reply.options]
    if set(ids) != known.keys() or len(ids) != len(known):
        raise ValueError("必须覆盖本批方案且每个方案仅登记一次。")
    required = constraints(board)
    evidence = {e.id: e for e in board.evidence}
    for row in reply.options:
        option = known[row.option_id]
        if row.option_version != option.version:
            raise ValueError("硬约束分析必须引用当前方案版本。")
        checked = [item.constraint_id for item in row.checks]
        if set(checked) != required.keys() or len(checked) != len(required):
            missing = [key for key in required if key not in checked]
            duplicated = sorted({key for key in checked if checked.count(key) > 1})
            extra = [key for key in dict.fromkeys(checked) if key not in required]
            detail = "；".join(part for part in (
                f"缺少 {'、'.join(missing)}" if missing else "",
                f"多出 {'、'.join(extra)}" if extra else "",
                f"重复 {'、'.join(duplicated)}" if duplicated else "",
            ) if part)
            raise ValueError(
                f"方案 {row.option_id} 的约束登记不完整（{detail or '未提供检查项'}）。"
                f"checks 必须逐个登记 constraints 的键 {'、'.join(required)}，每个键只出现一次。"
            )
        available = {ref for a in option.assumptions for ref in a.evidence_ids}
        available |= {
            issue.evidence_id for issue in board.objections
            if issue.option_id == option.id and issue.option_version == option.version
            and issue.evidence_id
        }
        for check in row.checks:
            if check.basis == "evidence":
                scoped = {e.id for e in board.evidence if e.constraint_id == check.constraint_id
                          and e.option_id == option.id and e.option_version == option.version}
                if not check.evidence_ids or not set(check.evidence_ids) <= (
                    (available | scoped) & evidence.keys()
                ):
                    raise ValueError("硬约束证据必须已经登记并关联当前方案。")
                expectation = {"PASS": "supported", "FAIL": "refuted"}.get(check.result)
                if expectation and any(evidence[i].judgment != expectation for i in check.evidence_ids):
                    raise ValueError("硬约束结论与证据判定不符。")
            elif check.evidence_ids or (check.result == "PASS" and check.basis == "unverified"):
                raise ValueError(
                    f"方案 {row.option_id} 的约束 {check.constraint_id} 登记为 "
                    f"{check.result}/{check.basis} 不合法：basis 为 unverified 时只能填 UNKNOWN 或 FAIL，"
                    "不得填 PASS，也不要填 evidence_ids；"
                    "只有 basis 为 evidence 且证据已登记时才能引用 evidence_ids。"
                )
            if required[check.constraint_id] == "范围与限制待确定" and check.result != "UNKNOWN":
                raise ValueError("用户尚未明确的限制只能登记为 UNKNOWN。")


def apply_feasibility(board: Blackboard, options: list[Option], reply: Feasibility) -> None:
    validate_feasibility(board, options, reply)
    checked = {item.option_id: item.checks for item in reply.options}
    for option in options:
        option.hard_constraint_results = checked[option.id]
        failures = [item.constraint_id for item in checked[option.id] if item.result == "FAIL"]
        option.status = (
            "rejected" if failures else
            "conditional" if any(item.result == "UNKNOWN" for item in checked[option.id]) else
            "active"
        )
        option.elimination_reason = f"违反硬约束 {'、'.join(failures)}" if failures else None
