"""Human choices narrow the current version set. Archived records remain on the board."""

from __future__ import annotations

import re
from collections import Counter

from assignment1 import exploration, scope_contract
from assignment1.convergence import candidate_deliberation, unresolved
from assignment1.options import constraints, normalized
from integration.schemas import (
    Blackboard,
    FunnelSnapshot,
    FunnelState,
    ScopeBaseline,
    ScopeDraft,
    ValidationIssue,
    digest,
)

BUCKETS = ("required_features", "excluded_features", "deferred_features")
TECHNICAL = re.compile(
    r"数据库|前端框架|后端框架|缓存策略|接口协议|代码组织|部署|编程语言|技术栈|"
    r"架构(?:模式|选型)|API\s*协议|认证实现|实现身份认证|框架|SQL|Redis|React|Vue|Docker|Kubernetes|REST|GraphQL|微服务",
    re.I,
)


def state(board: Blackboard) -> FunnelState | None:
    return board.deliberation.funnel_state if board.deliberation else None


def feature_id(name: str) -> str:
    return "F" + digest(normalized(name))[:10]


def features(f: FunnelState) -> dict:
    return {field: list(getattr(f, field)) for field in BUCKETS}


def registry(f):
    # Existing snapshots used a name digest. Allocate it once, keeping retired IDs reserved.
    records = {key: dict(row) for key, row in f.feature_registry.items()}
    for name in sum(features(f).values(), []):
        if any(row["name"] == name and not row["retired"] for row in records.values()):
            continue
        key = feature_id(name)
        if key in records:
            key = "F" + digest([name, sorted(records)])[:16]
        if key in records:
            raise ValueError("功能编号冲突")
        records[key] = dict(name=name, retired=False, parents=[], aliases=[])
    return records


def identities(f):
    return {row["name"]: key for key, row in registry(f).items() if not row["retired"]}


def make_baseline(board):
    f = state(board)
    ids = identities(f)
    data = {key: tuple((ids[name], name) for name in getattr(f, key)) for key in BUCKETS}
    data.update(version=sum(s.scope_frozen for s in f.stage_snapshots),
                frozen_option=board.deliberation.frozen_option,
                frozen_version=f.stage_snapshots[-1].versions[board.deliberation.frozen_option],
                decision_refs=tuple(s.decision_ref for s in f.stage_snapshots))
    key = digest(data)
    return ScopeBaseline(**data, scope_hash=key, baseline_id="H3-" + key[:16])


def seal(board):
    f = state(board)
    f.baseline = make_baseline(board)
    f.stage_snapshots[-1].scope_hash = f.baseline.scope_hash
    f.spec_status = "DRAFT"
    f.issues.clear()
    f.pending_draft = None
    f.legacy_documents.clear()


def context(board: Blackboard) -> dict:
    f = state(board)
    if not f:
        return {}
    result = {
        **features(f),
        "active_candidates": f.active_candidates,
        "preferences": f.user_preferences,
        "decision_refs": f.decision_refs,
        "option_id": board.deliberation.frozen_option,
        "version": board.deliberation.frozen_version,
        "hard_constraints": constraints(board),
        "scope_frozen": f.scope_frozen,
    }
    if f.scope_frozen:
        if f.baseline:
            result["scope_hash"] = f.baseline.scope_hash
        result["title"] = next(
            x.title for x in board.options if x.id == board.deliberation.frozen_option
        )
        ids = identities(f)
        result["aliases"] = {ref: row["aliases"] for ref, row in registry(f).items()
                             if row["aliases"] and row["name"] in f.required_features}
        result["requirements"] = {ids[x]: x for x in f.required_features}
        result["out_of_scope"] = {
            ids[x]: x for x in f.excluded_features + f.deferred_features
        }
        result["rule"] = (
            "设计规格标题原样使用 funnel.title。每项首版功能对应一项 Must 需求，逐字复制 requirements 的键和功能名作为 id 和 description，验收写出可观察结果。不得新增需求。"
        )
    return result


def brief(board, item):
    problem = board.deliberation.problem
    audience = "、".join(x.text for x in problem.stakeholders) if problem else ""
    scenario = "、".join(x.text for x in problem.scenarios) if problem else ""
    risks = [x.statement for x in item.assumptions if x.critical and x.status != "supported"]
    passes = sum(x.result == "PASS" for x in item.hard_constraint_results)
    reason = (
        f"{item.value} 覆盖 {len(item.addressed_problem_ids)} 项问题，"
        f"已通过 {passes} 项硬约束，{len(risks)} 项关键假设待核实。"
        f"成本估计为{item.estimated_cost or '待估算'}。"
    )
    opened = {x.id for x in unresolved(board, item, major_only=False)}
    related = [
        x for x in board.objections if x.option_id == item.id and x.option_version == item.version
    ]
    return {
        **item.model_dump(
            include={
                "id",
                "title",
                "approach",
                "value",
                "features",
                "limitations",
                "estimated_cost",
                "benefits",
                "validation_plan",
                "version",
            }
        ),
        "audience": item.audience or audience or board.frame.audience,
        "scenario": item.scenario or scenario or board.frame.goal,
        "data_dependency": item.data_dependency or "；".join(risks) or item.limitations,
        "feasibility": "；".join(risks or item.implementation_path or [item.approach]),
        "resolved": [x.reason for x in related if x.id not in opened],
        "unresolved": [x.reason for x in related if x.id in opened],
        "recommendation_reason": reason,
    }


def directions(board, target):
    f = FunnelState(initial_candidates=[x.id for x in board.options])
    board.deliberation.funnel_state = f
    candidates = []
    for x in board.options:
        if (
            not candidate_deliberation(board, x).scoring_eligible
            or not (x.addressed_problem_ids and x.estimated_cost and x.validation_plan)
            or any(
                normalized(label) in normalized(feature)
                for feature in x.features
                for label in scope_contract.exclusions(board).values()
            )
        ):
            f.elimination_reasons[x.id] = (
                x.elimination_reason or "未覆盖核心目标、违反硬约束或缺少成本及验证路径"
            )
            continue
        candidates.append(x)

    goals = {g.id for g in exploration.core_goals(board)}

    def rank(x):
        cost = re.search(r"(\d+(?:\.\d+)?)\s*人周", x.estimated_cost)
        return (
            sum(a.critical and a.status != "supported" for a in x.assumptions),
            sum(c.result != "PASS" for c in x.hard_constraint_results),
            -len(goals.intersection(x.addressed_problem_ids)),
            -len(set(x.addressed_problem_ids)),
            bool(re.search(r"高|昂贵|长期|多人", x.estimated_cost)),
            float(cost[1]) if cost else 1.0,
            -len(set(x.benefits)),
            x.id,
        )

    ordered = sorted(candidates, key=rank)
    keep = ordered[:target]
    for item in ordered[target:]:
        f.elimination_reasons[item.id] = "超过本轮方向预算，优先保留目标覆盖与风险表现较好的方向"
    if not keep:
        return {}
    first = keep[0]
    recommended = [first.id]
    if len(keep) > 1:

        def diversity(x):
            differences = sum(
                first.exploration_choices.get(k) != v for k, v in x.exploration_choices.items()
            )
            return (*rank(x)[:2], -differences, len(set(first.features) & set(x.features)), rank(x))

        recommended.append(min(keep[1:], key=diversity).id)
    options = [brief(board, item) for item in keep]
    for item in options:
        if item["id"] in recommended[1:]:
            item["recommendation_reason"] += (
                f"与「{first.title}」对照，可比较不同的功能与资源依赖。"
            )
    return {
        "round": 1,
        "recommended_ids": recommended,
        "options": options,
        "exclusions": list(scope_contract.exclusions(board).values()),
    }


def snapshot(board, decision, stage):
    ledger = board.deliberation
    f = state(board)
    if f.scope_frozen:
        f.feature_registry = registry(f)
    f.current_stage = stage
    f.decision_refs.append(decision.id)
    f.stage_snapshots.append(
        FunnelSnapshot(
            stage=stage,
            round=f.round,
            active_candidates=f.active_candidates.copy(),
            versions={x.id: x.version for x in board.options},
            timestamp=decision.answered_at,
            direction_frozen=f.direction_frozen,
            scope_frozen=f.scope_frozen,
            decision_ref=decision.id,
            features=features(f),
            registry_hash=digest(f.feature_registry) if f.scope_frozen else "",
            negotiation_round=ledger.negotiation_round,
            score_round=ledger.score_round,
        )
    )


    if f.scope_frozen:
        seal(board)


def narrow(board, ids, decision, round_no):
    ledger = board.deliberation
    f = state(board)
    before = f.active_candidates if f.round else f.initial_candidates
    if (
        not 1 <= len(ids) <= (3 if round_no == 1 else 1)
        or len(set(ids)) != len(ids)
        or not set(ids) <= set(before)
        or set(ids).intersection(f.eliminated_candidates)
    ):
        raise ValueError("候选必须来自上一轮保留集合")
    f.round = round_no
    f.allow_new_candidates = False
    board.shortlist, f.active_candidates = list(ids), list(ids)
    for x in board.options:
        if x.id not in ids:
            reason = (
                x.elimination_reason or "硬性阻塞：" + "、".join(blocked)
                if (blocked := candidate_deliberation(board, x).blocking_ids)
                else "用户排除方向"
                if x.id in decision.value.get("excluded_ids", [])
                else f"第 {round_no} 轮未选中"
            )
            f.elimination_reasons.setdefault(x.id, reason)
            if x.status not in {"merged", "superseded", "rejected"}:
                x.status = "superseded"
                x.elimination_reason = f.elimination_reasons[x.id]
        elif len(ids) == 1:
            ledger.frozen_option, ledger.frozen_version = x.id, x.version
            f.direction_frozen = True
    f.eliminated_candidates = list(f.elimination_reasons)
    f.locked_decisions.append(f"第 {round_no} 轮保留 " + "、".join(ids))
    if round_no == 1:
        f.excluded_features = decision.value.get("excluded_features", [])
    if pref := decision.value.get("preferences"):
        f.user_preferences.append(pref)
    snapshot(board, decision, "compare" if round_no == 1 else "refine")


class BaselineViolation(ValueError):
    """The authenticated funnel snapshots and the working state no longer agree."""


def guard(board):
    f = state(board)
    if f and f.scope_frozen and (not f.stage_snapshots or
                                 board.deliberation.frozen_option not in f.stage_snapshots[-1].versions):
        raise BaselineViolation("缺少冻结快照")
    if not f or not f.stage_snapshots:
        return
    active = set(f.active_candidates)
    prior = set(f.initial_candidates)
    for snap in f.stage_snapshots:
        approved = any(
            x["approved"]
            and x["decision_ref"] == snap.decision_ref
            and x["target"] == "direction"
            and snap.active_candidates == [x["name"]]
            for x in f.reopen_history
        )
        if not approved and not set(snap.active_candidates) <= prior:
            raise BaselineViolation("候选历史不是单调子集")
        prior = set(snap.active_candidates)
    live = {x.id for x in board.options if x.status not in {"merged", "superseded", "rejected"}}
    if (
        f.allow_new_candidates
        or active != prior
        or not live <= active
        or set(board.shortlist) - active
        or active.intersection(f.eliminated_candidates)
        or {x.id for x in board.options} != set(f.initial_candidates)
    ):
        raise BaselineViolation("检测到未经批准的候选变化")
    if f.direction_frozen:
        ledger = board.deliberation
        if active != {ledger.frozen_option}:
            raise BaselineViolation("产品方向发生变化")
        option = next(x for x in board.options if x.id == ledger.frozen_option)
        if option.version != ledger.frozen_version:
            raise BaselineViolation("方案版本与冻结记录不符")
    last = f.stage_snapshots[-1]
    if (
        f.scope_frozen != last.scope_frozen
        or f.direction_frozen != last.direction_frozen
        or features(f) != last.features
        or (last.registry_hash and last.registry_hash != digest(f.feature_registry))
        or (not last.registry_hash and bool(f.feature_registry))
        or len(active) != len(f.active_candidates)
        or set(f.eliminated_candidates) != set(f.initial_candidates) - active
    ):
        raise BaselineViolation("功能范围未经批准发生变化")

    if f.scope_frozen:
        if not {s.decision_ref for s in f.stage_snapshots} <= set(f.decision_refs):
            raise BaselineViolation("冻结基线决策引用变化")
        if not f.required_features or not set(f.decision_refs) <= {d.id for d in board.decisions}:
            raise BaselineViolation("冻结基线缺失功能或决策")
        if not last.scope_hash and f.baseline is None and "baseline" not in f.model_fields_set:
            seal(board)
            if board.engineering:
                for doc in (board.engineering.requirements, board.engineering.design,
                            board.engineering.plan, board.technical_report):
                    if doc and not doc.scope_hash:
                        f.legacy_documents.append(digest(doc.model_dump()))
                if board.engineering.requirements_approval:
                    f.spec_status = "FROZEN_WITH_NOTES"
        if f.baseline != make_baseline(board) or last.scope_hash != f.baseline.scope_hash:
            raise BaselineViolation("冻结基线未经批准发生变化")


def product_question(item):
    # Classify the outcome separately from the means of delivering it.
    choices = " ".join(x.label for x in item.options)
    subject = item.feature + " " + item.title
    implementation = re.search(
        r"(?:如何|怎么|怎样).{0,6}(?:实现|设计|部署|认证)|(?:选用|使用|采用|选择).{0,6}"
        r"(?:哪种|哪个|什么).{0,5}(?:架构|缓存|协议|框架|语言|认证方式)|表结构|数据表设计",
        subject, re.I,
    )
    if implementation:
        return None
    observable = re.search(
        r"离线|断网|多人.*编辑|协同编辑|校园网|校内网|学校内网|校外访问|校内访问|内网使用",
        subject,
    )
    # A delivery detail in the explanation should not veto a user-visible capability.
    if not observable and not TECHNICAL.search(subject):
        observable = re.search(r"用户|学生|教师|管理员|访客", item.user_impact) and re.search(
            r"能否|可以|不能|无需|无法|可用|允许|访问|查看|编辑|收到|需要", item.user_impact
        )
    if TECHNICAL.search(choices) and not observable:
        return None
    if not TECHNICAL.search(" ".join([item.feature, item.title, item.description, choices])):
        return item
    if not observable or TECHNICAL.search(item.feature.replace("部署", "")):
        return None
    # Keep stable feature and choice IDs while removing implementation details.
    label = item.feature
    if "部署" in label:
        label = "在学校内网使用" if "内网" in label else label.replace("部署", "使用")
    labels = {"required": "首版支持", "excluded": "不纳入", "deferred": "以后再做"}
    return item.model_copy(update={
        "title": f"首版是否需要{label}？",
        "description": f"决定用户在首版中能否使用这项能力：{label}",
        "options": [x.model_copy(update={"label": labels[x.disposition]}) for x in item.options],
        **{k: replacement for k, replacement in (
            ("user_impact", f"影响首版是否支持{label}"),
            ("cost_impact", "需评估额外开发和验证工作"),
            ("risk_impact", "需要验证实际使用条件"),
            ("recommendation_reason", f"按首版使用需求评估{label}"),
        ) if TECHNICAL.search(getattr(item, k))},
    })


def prepare(draft: ScopeDraft, excluded: list[str]) -> ScopeDraft:
    kept = []
    deferred = list(draft.deferred)
    seen = set()
    for item in draft.tradeoffs:
        if any(normalized(x) in normalized(item.feature) for x in excluded):
            continue
        item = product_question(item)
        if item is None:
            continue
        if item.decision_id in seen or any(x.feature == item.feature for x in kept):
            raise ValueError("取舍编号或功能重复")
        seen.add(item.decision_id)
        kept.append(item)
    pending = {item.feature for item in kept} | set(excluded)
    required = [
        x
        for x in draft.required
        if x not in pending and not any(normalized(term) in normalized(x) for term in excluded)
    ]
    deferred = [x for x in deferred if x not in pending and x not in required]
    if not required:
        raise ValueError("缺少不依赖取舍的核心功能")
    check_lists(
        {
            "required_features": required,
            "deferred_features": deferred,
            "excluded_features": [item.feature for item in kept],
        }
    )
    return draft.model_copy(update={"required": required, "deferred": deferred, "tradeoffs": kept})


def question(f):
    draft = f.scope_draft
    return {
        "round": 3,
        **draft.model_dump(),
        "excluded_features": f.excluded_features,
        "alternatives": [
            x.id for t in draft.tradeoffs for x in t.options if x.id != t.recommended_option
        ],
        "locked_decisions": f.locked_decisions,
    }


def check_lists(value):
    counts = Counter()
    for key in BUCKETS:
        items = value.get(key, [])
        if not isinstance(items, list) or any(
            not isinstance(x, str) or not x.strip() or len(x) > 120 or not normalized(x)
            for x in items
        ):
            raise ValueError("功能必须是非空短名称列表")
        counts.update(normalized(x) for x in items)
    if any(n > 1 for n in counts.values()):
        raise ValueError("必需、排除和延期功能不能重复或冲突")


def resolve_scope(payload, value):
    check_lists(value)
    choices = value.get("choices", {})
    if not isinstance(choices, dict):
        raise ValueError("请按决策编号提交取舍")
    rows = {x["decision_id"]: x for x in payload["tradeoffs"]}
    if set(choices) - rows.keys():
        raise ValueError("未知取舍编号")
    if value.get("choice") == "alternative":
        matches = [
            k for k, t in rows.items() if any(o["id"] == value["option_id"] for o in t["options"])
        ]
        if len(matches) != 1:
            raise ValueError("请按决策编号指定替代项")
        choices = {**choices, matches[0]: value["option_id"]}
    labels = {}
    for disposition in ("required", "deferred"):
        for label in payload[disposition]:
            labels[label] = disposition + "_features"
    fixed = payload["excluded_features"]
    labels.update(dict.fromkeys(fixed, "excluded_features"))
    resolved = {}
    for key, row in rows.items():
        selected = choices.get(key, row["recommended_option"])
        option = next((x for x in row["options"] if x["id"] == selected), None)
        if not option:
            raise ValueError("无效的取舍选项")
        labels[row["feature"]] = option["disposition"] + "_features"
        resolved[key] = selected
    for bucket in BUCKETS:
        for name in value.get(bucket, []):
            name = name.strip()
            if bucket != "excluded_features" and any(
                normalized(x) in normalized(name) for x in fixed
            ):
                raise ValueError("不能覆盖已确认的排除功能")
            labels[name] = bucket
    result = {key: [x for x in labels if labels[x] == key] for key in BUCKETS}
    check_lists(result)
    for item in result["required_features"]:
        if any(
            normalized(x) in normalized(item)
            for x in result["excluded_features"] + result["deferred_features"]
        ):
            raise ValueError("首版功能包含已排除或延期的范围")
    if not 1 <= len(result["required_features"]) <= 32:
        raise ValueError("首版须有 1 到 32 项功能")
    return result, resolved


def freeze(board, decision, result):
    f = state(board)
    for key, names in result.items():
        setattr(f, key, names)
    if note := decision.value.get("custom_decision"):
        f.user_preferences.append(note)
    f.round, f.scope_frozen, f.open_questions = 3, True, []
    f.locked_decisions.append("首版功能 " + "、".join(f.required_features))
    snapshot(board, decision, "frozen")


def outside_scope_mention(part, label):
    """Negation applies to its own list, never to a later positive action."""
    text = normalized(part)
    term = normalized(label)
    for match in re.finditer(re.escape(term), text):
        prefix = text[:match.start()]
        if re.search(r"(?:后续版本|未来版本|下个版本|二期|未来规划|v2)(?:再|将|考虑|计划|支持|实现|提供|新增|开发|引入|加入|可)*$", prefix):
            continue
        actions = list(re.finditer(
            r"(?:不|不得|禁止|无需)(?:再|直接|额外|强制)?(?:新增|引入|包含|纳入|支持|提供|实现|开发|启用|含|做)|禁止|不得|无需|"
            r"排除|延期|推迟|后续版本|暂缓|新增|引入|纳入|支持|提供|实现|开发|启用|必须|改为|但是|而是",
            prefix,
        ))
        if actions and actions[-1][0].startswith(("不", "禁止", "无需", "排除", "延期", "推迟", "后续版本", "暂缓")):
            continue
        if re.match(r"(?:功能)?(?:暂不|不纳入|不支持|不提供|不实现|不新增|延期|推迟|排除)", text[match.end():]):
            continue
        return True
    return False


def validate_text(board, surfaces):
    f = state(board)
    for location, text in surfaces:
        validate_scope_text(features(f), constraints(board), [(location, text)], identities(f))
        if restricted(board, text):
            raise ValueError(f"{location} 引用非首版功能或历史别名")


def validate_scope_text(scope, hard_constraints, surfaces, ids=None):
    for location, text in surfaces:
        for ref, rule in hard_constraints.items():
            # Numeric caps with an explicit unit. Match the same subject only.
            bound = re.search(
                r"([\w]{2,8})(不得超过|不超过|至多|最多|≤|至少|不少于|≥)\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]+|毫秒|秒|分钟|小时|人|个|次|天|周)",
                rule,
            )
            if not bound:
                continue
            subject, op, value, unit = bound.groups()
            for found in re.finditer(
                re.escape(subject[-2:])
                + r"(?:为|是|需|支持|最多|至少|不超过|至多|≤|≥)?\s*(\d+(?:\.\d+)?)\s*"
                + re.escape(unit),
                text,
            ):
                lower = op in {"至少", "不少于", "≥"}
                if float(found[1]) < float(value) if lower else float(found[1]) > float(value):
                    raise ValueError(f"{location} 违反硬约束 {ref} {rule}")
        for label in scope["excluded_features"] + scope["deferred_features"]:
            if (ref := ids[label] if ids else feature_id(label)) in text:
                raise ValueError(f"{location} 引用非首版功能编号 {ref}")
            for part in re.split(r"[。；;！？!?，,\n]", text):
                if outside_scope_mention(part, label):
                    raise ValueError(f"{location} 引入非首版功能 {label}")


def bound(f, doc):
    return doc.scope_hash == f.baseline.scope_hash or (
        not doc.scope_hash and digest(doc.model_dump()) in f.legacy_documents
    )


def validate_spec(board, spec, *, final=True):
    f = state(board)
    if not f:
        return
    guard(board)
    ledger = board.deliberation
    if f.baseline and not bound(f, spec):
        raise ValueError("文档范围版本不一致")
    if (
        not f.scope_frozen
        or not board.proposal
        or (board.proposal.option_id, board.proposal.option_version)
        != (ledger.frozen_option, ledger.frozen_version)
    ):
        raise ValueError("方案方向或版本与冻结记录不一致")
    if final or spec.decision_context:
        ctx = spec.decision_context
        if not ctx or (ctx.option_id, ctx.option_version) != (
            ledger.frozen_option,
            ledger.frozen_version,
        ):
            raise ValueError("交付方向或版本不一致")
        actual = {d.id for d in board.decisions}
        if not set(f.decision_refs) <= set(ctx.decision_ids) & actual or not f.decision_refs:
            raise ValueError("缺少人工决策引用")
        if ctx.hard_constraints != constraints(board):
            raise ValueError("硬约束记录变化")
    current = next(x for x in board.options if x.id == ledger.frozen_option)
    if not candidate_deliberation(board, current).scoring_eligible:
        raise ValueError("当前方向已有硬阻塞")
    if normalized(spec.title) != normalized(current.title):
        raise ValueError("规格标题与已选方向不一致")
    expected = context(board)["requirements"]
    actual = {x.id: x.description for x in spec.requirements if x.priority == "Must"}
    if expected != actual or len(spec.requirements) != len(expected):
        raise ValueError(
            f"首版需求与冻结功能不符，缺少或改写 {sorted(expected.items() - actual.items())}，"
            f"额外需求 {sorted({x.id for x in spec.requirements} - expected.keys())}"
        )
    validate_text(
        board,
        [
            ("标题", spec.title),
            *scope_contract.spec_sections(spec),
            *(("约束", x) for x in spec.constraints),
        ],
    )
    scope_contract.validate_content(board, spec)
    if final:
        from assignment1.traceability import decision_snapshot
        if spec.decision_context != decision_snapshot(board, current):
            raise ValueError("签署决策、需求或约束与当前规格不一致")


def record_issue(board, stage, code, description, *, feature="", path="", severity="core", action=""):
    issue = ValidationIssue(code=code, severity=severity, artifact_type=stage, feature_id=feature,
                            field_path=path, description=description, repair_action=action,
                            blocking=severity != "note")
    if issue not in state(board).issues:
        state(board).issues.append(issue)
    return issue


def restricted(board, text):
    f = state(board)
    records = registry(f)
    allowed = dict(f.baseline.required_features) if f.baseline else set(identities(f).values())
    if any(ref not in allowed for ref in re.findall(r"F[a-f0-9]{10,16}(?![a-f0-9])", text)):
        return True
    for label, ref in identities(f).items():
        if label in f.required_features:
            continue
        terms = [label, *records[ref]["aliases"], *scope_contract.scope_terms(label)]
        if normalized(label) in {"ai推荐", "ai推荐功能", "智能推荐"}:
            terms.extend(["智能推荐", "AI推荐", "个性化推荐"])
        if normalized(label) in {"预约", "预约功能", "在线预约", "自动预约"} and not any("预约" in name for name in f.required_features):
            terms.extend(["预约", "预订", "预定座位"])
        if ref in text or any(outside_scope_mention(part, term) for term in terms if term
                              for part in re.split(r"[。；;！？!?，,\n]", text)):
            return True
    return False


def clean_text(board, text):
    return "".join(part for part in re.findall(r"[^。；;！？!?，,\n]+[。；;！？!?，,\n]*", text)
                   if not restricted(board, part)).strip()


def scoped_input(board, source):
    scope = context(board)
    references = {k: source[k] for k in ("已确认设计决策", "关联证据", "当前方案的人工裁决",
                                         "重大裁决落实规则", "硬约束原文") if k in source}
    references.update(board.design_reference_context())
    return {
        "想法": clean_text(board, board.idea) or scope["title"],
        "候选方案及版本": {"title": scope["title"], "id": scope["option_id"], "version": scope["version"]},
        "唯一首版骨架": scope["requirements"],
        "仅供实现参考，不得增加功能": references,
        "仅作风险，不得转为需求": [source["待验证条件"], source["关联异议"], board.proposal_review_issues],
        "修改意见": board.engineering.feedback,
    }


def dependency_conflict(board, spec):
    surfaces = [*scope_contract.spec_sections(spec), *(("约束", v) for v in spec.constraints)]
    for path, text in surfaces:
        for sentence in re.split(r"[。；;\n]", text):
            if restricted(board, sentence) and re.search(
                r"无(?:法替代|替代(?:方案|实现)?)|唯一(?:依赖|路径|途径)|必须依赖|只能依赖|不可替代", sentence
            ):
                return path, sentence
    return None


def normalize_rows(board, spec, signed=None):
    required = context(board)["requirements"]
    inverse = {name: ref for ref, name in required.items()}
    revised = spec.model_copy(deep=True)
    rows, rebound = {}, {}
    for row in revised.requirements:
        ref = inverse.get(row.description)
        if ref and ref not in rows and (row.id == ref or row.id not in required):
            if row.id != ref:
                rebound[row.id] = ref
            row.id, row.priority = ref, "Must"
            rows[ref] = row
    if signed:
        rows = {r.id: r.model_copy(deep=True) for r in signed.requirements}
    revised.requirements = [rows[k] for k in required if k in rows]
    revised.title = context(board)["title"]
    revised.overview = clean_text(board, revised.overview) or "、".join(required.values())[:1200]
    revised.assumptions = [v for x in revised.assumptions if (v := clean_text(board, x))]
    revised.constraints = [v for x in revised.constraints if (v := clean_text(board, x))]
    for module in revised.modules:
        module.requirement_ids = list(dict.fromkeys(rebound.get(k, k) for k in module.requirement_ids
                                                    if rebound.get(k, k) in required))
        module.responsibility = clean_text(board, module.responsibility)
    revised.modules = [m for m in revised.modules if m.requirement_ids and m.responsibility
                       and not restricted(board, m.name)]
    if signed:
        revised.constraints = list(dict.fromkeys([*signed.constraints, *revised.constraints]))
        for original in signed.modules:
            uncovered = set(original.requirement_ids) - {k for m in revised.modules for k in m.requirement_ids}
            if uncovered:
                existing = next((m for m in revised.modules if m.id == original.id), None)
                if not existing:
                    revised.modules.append(original.model_copy(deep=True))
                elif (existing.name, existing.responsibility) == (original.name, original.responsibility):
                    existing.requirement_ids.extend(sorted(uncovered))
    modules = {m.id for m in revised.modules}
    revised.interfaces = [i for i in revised.interfaces if i.source_module in modules
                          and i.target_module in modules | {None} and not restricted(board, i.name+"。"+i.contract)]
    revised.entities = [e for e in revised.entities if e.module_id in modules
                        and not restricted(board, "。".join([e.name, *e.fields]))]
    for flow in revised.flows:
        flow.requirement_id = rebound.get(flow.requirement_id, flow.requirement_id)
    revised.flows = [v for v in revised.flows if v.requirement_id in required and set(v.module_ids) <= modules
                     and set(v.interface_ids) <= {i.id for i in revised.interfaces}
                     and set(v.entity_ids) <= {e.id for e in revised.entities}
                     and not restricted(board, "。".join(v.steps))]
    return revised, rebound


def local_repair(board, spec, limit, stage):
    """Restore only missing rows, map their modules and retain all unrelated content."""
    from integration.planning import DesignSpecification, fingerprint

    f = state(board)
    required = context(board)["requirements"]
    spec = spec.model_copy(update={"scope_hash": f.baseline.scope_hash})
    baseline = board.engineering.requirements if stage == "engineering_design" else None
    if not limit:
        return spec
    if baseline and board.engineering.requirements_approval != fingerprint(baseline):
        raise ValueError("未确认的需求不能用于修复")
    if conflict := dependency_conflict(board, spec):
        raise ValueError(f"{conflict[0]} 存在排除项依赖：{conflict[1]}")
    revised, rebound = normalize_rows(board, spec, baseline)
    missing = required.keys() - {r.id for r in revised.requirements}
    if missing:
        for ref in sorted(missing):
            record_issue(board, stage, "MISSING_REQUIRED", "验收缺口", feature=ref, path="requirements")
        raise ValueError(f"验收缺口：{sorted(missing)} 缺少可核对的验收行为")
    if revised.model_dump() != spec.model_dump():
        f.repairs.append({"stage": stage, "rebound": rebound, "action": "normalize"})
    return DesignSpecification.model_validate(revised.model_dump())


REOPEN_CAUSES = {
    "user_change": "用户修改需求",
    "infeasible": "新证据证明重大不可行",
    "hard_constraint": "发现硬约束冲突",
    "feature_conflict": "必需功能冲突",
}


def reopen_targets(board):
    """Only a formerly reviewed, still feasible finalist may replace the winner by explicit vote."""
    f = state(board)
    if not f or not f.stage_snapshots:
        return {}
    targets = {}
    for x in board.options:
        if (
            x.id in f.stage_snapshots[0].active_candidates
            and x.id in f.eliminated_candidates
            and x.status == "superseded"
            and x.id in board.deliberation.score_summaries
            and candidate_deliberation(
                board, x.model_copy(update={"status": "active"})
            ).scoring_eligible
        ):
            targets[x.id] = x.title
    return targets


def change_request(board, change, limit):
    f = state(board)
    if not f or not f.scope_frozen or len(f.reopen_history) >= limit:
        raise ValueError("范围尚未冻结或已达重新开放上限")
    cause, evidence = change.get("cause"), change.get("evidence")
    if (
        not isinstance(cause, str)
        or cause not in REOPEN_CAUSES
        or not isinstance(evidence, str)
        or not 4 <= len(evidence.strip()) <= 1200
    ):
        raise ValueError("需要允许的变更原因和明确证据")
    guard(board)
    key = change.get("target")
    name = change.get("name")
    extra = {}
    if key in ("rename", "split", "merge", "delete"):
        old, new = change.get("sources"), change.get("names", [])
        if not isinstance(old, list) or not isinstance(new, list) or not old or any(
            not isinstance(x, str) or x not in f.required_features for x in old
        ) or len(set(old)) != len(old):
            raise ValueError("请选择当前首版的来源功能")
        if (len(old) > 1) != (key == "merge") or (
            len(new) < 2 if key == "split" else len(new) != int(key != "delete")
        ):
            raise ValueError("变更的来源与目标数量不符")
        updated = features(f)
        updated["required_features"] = [x for x in f.required_features if x not in old] + new
        check_lists(updated)
        if not 1 <= len(updated["required_features"]) <= 32 or any(
            x.strip() != x or x in old for x in new
        ):
            raise ValueError("请保留 1 到 32 项功能且新名称不能与来源相同")
        validate_text(board, [("范围变更", x) for x in new])
        if any(normalized(label) in normalized(x)
               for x in new for label in scope_contract.exclusions(board).values()):
            raise ValueError("不得绕过用户排除的范围")
        extra = dict(sources=old, names=new, source_ids=[identities(f)[x] for x in old])
        name = "、".join(old) + " → " + ("、".join(new) or "删除")
        affected = [s.decision_ref for s in f.stage_snapshots if s.round == 3]
    elif key == "direction":
        if not isinstance(name, str) or name not in reopen_targets(board):
            raise ValueError("只能明确改选首轮保留且已评审可行的方向")
        affected = [s.decision_ref for s in f.stage_snapshots if s.round >= 2]
    else:
        if key not in BUCKETS or not isinstance(name, str) or name.strip() != name:
            raise ValueError("请指定单个功能和新范围")
        if name in getattr(f, key):
            raise ValueError("该功能范围未改变")
        updated = features(f)
        for names in updated.values():
            if name in names:
                names.remove(name)
        updated[key].append(name)
        check_lists(updated)
        if not 1 <= len(updated["required_features"]) <= 32:
            raise ValueError("首版须保留 1 到 32 项功能")
        if key == "required_features" and any(
            normalized(x) in normalized(name) for x in scope_contract.exclusions(board).values()
        ):
            raise ValueError("不得通过范围变更绕过用户硬约束")
        affected = [
            s.decision_ref
            for s in f.stage_snapshots
            if s.round == 3 or name in s.features["excluded_features"]
        ]
    return {
        "cause": cause,
        "evidence": evidence,
        "target": key,
        "name": name,
        **extra,
        "affected": affected,
        "before": features(f),
        "direction": board.deliberation.frozen_option,
    }


def apply_change(board, request, record):
    ledger = board.deliberation
    f = state(board)
    if record.kind != "funnel_reopen" or record.actor != "human":
        raise ValueError("变更需要人工批准")
    if request != change_request(board, request, len(f.reopen_history) + 1):
        raise ValueError("范围变更与当前版本不一致")
    approved = record.value["approve"]
    f.reopen_history.append(
        {
            **request,
            "approved": approved,
            "decision_ref": record.id,
            "timestamp": record.answered_at,
        }
    )
    if not approved:
        return
    name, target = request["name"], request["target"]
    if "source_ids" in request:
        records = registry(f)
        for ref in request["source_ids"]:
            row = records[ref]
            if target == "rename":
                row["aliases"] = [*row["aliases"], row["name"]]
                row["name"] = request["names"][0]
            else:
                row["retired"] = True
        f.feature_registry = records
        f.required_features = [x for x in f.required_features if x not in request["sources"]] + request["names"]
        records = registry(f)
        new_ids = {row["name"]: key for key, row in records.items() if not row["retired"]}
        if target != "rename":
            for label in request["names"]:
                records[new_ids[label]]["parents"] = list(request["source_ids"])
        f.feature_registry = records
    elif target == "direction":
        prior = next(x for x in board.options if x.id == ledger.frozen_option)
        winner = next(x for x in board.options if x.id == name)
        prior.status, prior.elimination_reason = "superseded", f"人工变更 {record.id}"
        winner.status, winner.elimination_reason = "active", None
        del f.elimination_reasons[name]
        f.elimination_reasons[prior.id] = prior.elimination_reason
        f.eliminated_candidates = list(f.elimination_reasons)
        ledger.frozen_option, ledger.frozen_version = name, winner.version
        board.shortlist, f.active_candidates = [name], [name]
    else:
        for key in BUCKETS:
            if name in getattr(f, key):
                getattr(f, key).remove(name)
        getattr(f, target).append(name)
    f.locked_decisions.append(f"{record.id} {name} → {target}")
    snapshot(board, record, "reopened")


def upgrade(board):
    """Reconstruct the old shortlist without pretending a free-text reply froze features."""
    f = state(board)
    ledger = board.deliberation
    f.initial_candidates = [x.id for x in board.options]
    f.eliminated_candidates = [x.id for x in board.options if x.id not in f.active_candidates]
    for x in board.options:
        if x.id in f.eliminated_candidates:
            f.elimination_reasons[x.id] = x.elimination_reason or "历史人工筛选未保留"
            if x.status == "active":
                x.status = "superseded"
    board.shortlist = list(f.active_candidates)
    f.direction_frozen = len(f.active_candidates) == 1
    if f.direction_frozen:
        option = next(x for x in board.options if x.id in board.shortlist)
        ledger.frozen_option, ledger.frozen_version = option.id, option.version
    if f.round == 3:
        # Legacy free text is a preference, not an authenticated feature manifest.
        f.user_preferences.extend(f.locked_decisions)
        f.round = 2
    decision = next(
        (d for d in reversed(board.decisions) if d.kind in {"select", "shortlist"}), None
    )
    if decision:
        if decision.id in f.decision_refs:
            f.decision_refs.remove(decision.id)
        snapshot(board, decision, "migrated")
