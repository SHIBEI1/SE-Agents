from __future__ import annotations

import re
from collections.abc import Iterable

from assignment1.convergence import assumption_pending, constraint_pending, unresolved
from assignment1.options import constraints, normalized
from integration.planning import (
    DesignSpecification,
    SpecRequirement,
    validate_spec,
    weak_acceptance,
)
from integration.schemas import Blackboard

NON_GOAL = re.compile(
    r"^(?:(?:首版|第一版|MVP|本期|本阶段)[\s：:，,]*)?"
    r"(?:不支持|不提供|不实现|不包含|不包括|不开发|排除)[\s：:]*([^\n。；;]+)",
    re.IGNORECASE,
)
INDEPENDENCE = re.compile(
    r"^(?:(?:首版|第一版|MVP|本期|本阶段)[\s：:，,]*)?"
    r"(?:必须\s*)?(?:不依赖|不可依赖|不得依赖|禁止依赖|无须依赖|无需依赖)"
    r"[\s：:]*([^\n。；;，,]+)",
    re.IGNORECASE,
)
ENABLES = r"支持|提供|实现|增加|新增|允许|提交|发起|办理|确认|创建|接收|执行|可进行|可以"
DENIES = r"不(?:支持|提供|实现|允许|开发)|禁止|不得|拒绝|排除|关闭|移除|无需"
DEFERRED = re.compile(r"^(?:首版后|后续版本|后续迭代|未来版本|二期|第三阶段|第二阶段)")
RULING_SENTENCE = re.compile(r"[。；;！？!?\n]+")
RULING_PART = re.compile(r"[，,]")
FORBIDDEN_ACTION = re.compile(r"^(?:(?:系统|首版|本期)\s*)?(?:禁止|不得|不允许|不可|不能|不支持)(.+)$")
FALLBACK_ACTION = re.compile(r"^(?:则|默认)?(?:转交|转入|转为|切换为|切换到|改用|回退至|启用)(.+)$")
NEGATED_ACTION = r"禁止|不得|不允许|不可|不能|不支持|拒绝|不再|无需|无须|不需要|跳过|取消"
PLACEHOLDERS = {
    "待定", "待补充", "后续确认", "暂无", "同需求", "正常", "正常运行", "符合要求",
    "达到预期", "按预期工作", "能够使用", "可用", "tbd", "todo", "na", "none",
}


def scope_constraints(board: Blackboard) -> dict[str, str]:
    problem = board.deliberation.problem if board.deliberation else None
    if not problem:
        return {}
    return {**constraints(board), **{
        item.id: item.text for item in problem.non_goals if item.origin == "user"
    }}


def exclusions(board: Blackboard) -> dict[str, str]:
    excluded = {}
    for ref, text in scope_constraints(board).items():
        if INDEPENDENCE.match(text.strip()):
            continue
        match = NON_GOAL.match(text.strip())
        if match:
            label = match[1].strip(" 、，,。")
        elif ref.startswith("NG-"):
            label = text.strip(" 、，,。")
        else:
            continue
        if 2 <= len(label) <= 50:
            excluded[ref] = label
    return excluded


def excluded_dependencies(board: Blackboard) -> dict[str, str]:
    return {
        ref: match[1].strip() for ref, text in scope_constraints(board).items()
        if (match := INDEPENDENCE.match(text.strip()))
    }


def positive_reference(text: str, label: str) -> bool:
    term = re.escape(label)
    for fragment in re.split(r"[。；;！？!?，,\n]", text):
        if DEFERRED.match(fragment.strip()):
            continue
        if re.search(rf"(?:{DENIES})[^。]{{0,15}}{term}", fragment):
            continue
        if re.search(
            rf"(?:{ENABLES}).{{0,10}}{term}|^\s*(?:在线)?{term}(?:功能|流程|模块|能力)?\s*$",
            fragment,
        ):
            return True
    return False


def required_dependency(text: str, label: str) -> bool:
    term = re.escape(label)
    for fragment in re.split(r"[。；;！？!?，,\n]", text):
        if DEFERRED.match(fragment.strip()):
            continue
        if re.search(
            rf"(?:不依赖|不要求|不需要|无需|无须|不可依赖|不得依赖|禁止依赖).{{0,8}}{term}", fragment,
        ):
            continue
        if re.search(
            rf"(?:必须|必需|依赖|需要|须要|需先|需接入|需连接).{{0,12}}{term}"
            rf"|{term}.{{0,10}}(?:是必需|为前提|方可|才能)", fragment,
        ):
            return True
    return False


def scope_terms(label: str) -> list[str]:
    terms = []
    for part in re.split(r"[、]|以及", label):
        term = re.sub(r"(?:等)?(?:功能|能力|模块)$", "", part.strip()).strip()
        if len(term) >= 2:
            terms.append(term)
    return terms or [label]


def is_placeholder_acceptance(requirement: SpecRequirement) -> bool:
    acceptance = normalized(requirement.acceptance)
    return (
        weak_acceptance(requirement.acceptance) or acceptance in PLACEHOLDERS
        or acceptance == normalized(requirement.description)
        or bool(re.fullmatch(r"(?:待定|todo|tbd|同上|待补充)(?:[a-z0-9]+)?", acceptance))
    )


def spec_sections(spec: DesignSpecification) -> list[tuple[str, str]]:
    return [
        ("规格概述", spec.overview),
        *((f"实体 {e.id}", "。".join([e.name, *e.fields])) for e in spec.entities),
        *((f"流程 {f.id}", "。".join(f.steps)) for f in spec.flows),
        *((f"需求 {item.id}", f"{item.description}。{item.acceptance}") for item in spec.requirements),
        *((f"模块 {item.id}", f"{item.name}。{item.responsibility}") for item in spec.modules),
        *((f"接口 {item.id}", f"{item.name}。{item.contract}") for item in spec.interfaces),
    ]


def ruling_clauses(choice: str) -> list[str]:
    return [part.strip() for part in RULING_SENTENCE.split(choice) if normalized(part)]


def clause_present(clause: str, text: str) -> bool:
    # Keep the trigger and response together in one sentence.
    target = normalized(clause)
    return any(target in normalized(fragment) for fragment in RULING_SENTENCE.split(text))


def validate_ruling_text(adr: str, choice: str, surfaces: Iterable[tuple[str, str]]) -> None:
    parts = [part.strip() for sentence in ruling_clauses(choice) for part in RULING_PART.split(sentence)]
    forbidden = [match[1].strip() for part in parts if (match := FORBIDDEN_ACTION.match(part))]
    fallbacks = [match[1].strip() for part in parts if (match := FALLBACK_ACTION.match(part))]
    for location, text in surfaces:
        for sentence in RULING_SENTENCE.split(text):
            if DEFERRED.match(sentence.strip()):
                continue
            for fragment in RULING_PART.split(sentence):
                for action in forbidden:
                    term = re.escape(action)
                    if re.search(rf"(?:{ENABLES}|直接|自动|并|改为|改用).{{0,8}}{term}|^\s*{term}\s*$", fragment):
                        if not re.search(rf"(?:{NEGATED_ACTION}).{{0,15}}{term}", fragment):
                            raise ValueError(f"{location} 与裁决 {adr} 冲突，执行了禁止的行为「{action}」。")
                for action in fallbacks:
                    if re.search(rf"(?:{NEGATED_ACTION}).{{0,8}}{re.escape(action)}", fragment):
                        raise ValueError(f"{location} 与裁决 {adr} 冲突，取消了要求的退路「{action}」。")


def validate_ruling_requirements(adr: str, choice: str, requirements: Iterable[SpecRequirement]) -> None:
    required = [item for item in requirements if item.priority == "Must"]
    for clause in ruling_clauses(choice):
        if not any(clause_present(clause, item.description) and clause_present(clause, item.acceptance)
                   for item in required):
            raise ValueError(f"裁决 {adr} 的条款「{clause}」必须同时落实在关联的必需需求和验收标准。")


def validate_content(board: Blackboard, spec: DesignSpecification) -> None:
    if not board.deliberation or not board.deliberation.problem:
        validate_spec(spec)
        return
    for requirement in spec.requirements:
        if requirement.priority == "Must" and is_placeholder_acceptance(requirement):
            raise ValueError(f"{requirement.id} 的验收标准需要实际可检查的结果。")
    features = spec_sections(spec)
    for ref, label in exclusions(board).items():
        terms = scope_terms(label)
        for scope_id, description in features:
            if any(positive_reference(description, term) for term in terms):
                raise ValueError(f"{scope_id} 引入了用户排除的范围 {ref}（{label}）。")
    validate_spec(spec)
    for ref, label in excluded_dependencies(board).items():
        for scope_id, description in features:
            if any(required_dependency(description, term) for term in scope_terms(label)):
                raise ValueError(f"{scope_id} 引入了被约束排除的强制依赖 {ref}（{label}）。")
    option = selected_option(board)
    if option:
        pending = set(assumption_pending(board, option))
        for assumption in option.assumptions:
            if assumption.id not in pending or len(normalized(assumption.statement)) < 6:
                continue
            for _, statement in features:
                for clause in re.split(r"[。；;\n!?！？]", statement):
                    if normalized(assumption.statement) in normalized(clause) and not re.search(
                        r"假设|待核查|待验证|需确认|尚未|如果|前提|验证通过后|条件", clause,
                    ):
                        raise ValueError(f"{assumption.id} 尚待验证，不能把假设写成无条件事实。")


def selected_option(board: Blackboard):
    return next((
        item for item in board.options if board.proposal and item.id == board.proposal.option_id
    ), None)


def unresolved_conditions(board: Blackboard) -> dict[str, str]:
    option = selected_option(board)
    if not option:
        return {}
    unchecked = constraint_pending(board, option)
    unknown = assumption_pending(board, option)
    result = {ref: text for ref, text in constraints(board).items() if ref in unchecked}
    result.update({row.id: f"{row.statement}。验证方案 {row.verification_plan}"
                   for row in option.assumptions if row.id in unknown})
    result.update({row.id: f"{row.reason}。下一步 {row.action}" for row in unresolved(board, option)})
    result.update({
        row.id: f"人工接受剩余风险。{row.reason}" for row in board.objections
        if row.status == "waived" and row.option_id == option.id
    })
    return result
