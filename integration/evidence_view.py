"""Read-only projections of persisted evidence for the workshop."""
from __future__ import annotations

import json

from integration.acceptance import trace_matrix
from integration.context_budget import cached_tokens
from integration.presentation import ISSUE_STATUS, STAGES
from integration.schemas import DIMENSIONS, ROLE_NAMES, Blackboard


def requirement_view(board):
    matrix = trace_matrix(board)
    rows = []
    tasks = board.engineering.tasks if board.engineering else {}
    for row in matrix["rows"]:
        ids = dict.fromkeys(row["development_tasks"] + row["verification_ids"])
        hashes = [f"{tid} · {path} · {digest}" for tid in ids if tid in tasks
                  for path, digest in tasks[tid].sha256.items()]
        rows.append({
            "需求": row["requirement_id"] + " " + row["description"],
            "验收状态": row["state_label"], "缺口": "；".join(row["verification_gaps"]),
            "来源": "、".join(row["source_ids"]), "设计模块": "、".join(row["modules"]),
            "流程": "、".join(row["flows"]), "开发任务": "、".join(row["development_tasks"]),
            "验收任务": "、".join(t["id"] + " · " + t["status_label"] for t in row["verification_tasks"]),
            "验收条件": row["acceptance"],
            "测试用例": "；".join(f"{t['id']} · {t['given']} → {t['when']} → {t['then']}"
                             for t in row["test_cases"]),
            "验收证据": "；".join(row["evidence"]), "SHA-256": "；".join(hashes),
        })
    return rows, matrix["gaps"]


def issue_view(board):
    decisions = {d.id: d for d in board.decisions}
    history = board.deliberation.objection_history if board.deliberation else []
    rows = []
    for issue in [*history, *board.objections]:
        decision = decisions.get(issue.decision_id)
        ids = [issue.evidence_id, *(k for t in issue.transitions for k in t.evidence_ids)]
        if decision:
            ids.extend(decision.value.get("evidence_ids") or [])
        steps = [
            f"{ISSUE_STATUS[t.from_status]} → {ISSUE_STATUS[t.to_status]} "
            f"({ROLE_NAMES.get(t.actor, t.actor)} · v{t.option_version}) {t.rationale}"
            for t in issue.transitions
        ]
        rows.append({
            "异议": issue.id, "方案": f"{issue.option_id} v{issue.option_version}",
            "状态": ISSUE_STATUS[issue.status], "提出者": ROLE_NAMES.get(issue.author, issue.author),
            "独立评审": ROLE_NAMES.get(issue.reviewer, "未登记"), "理由": issue.reason,
            "状态流转": "；".join(steps), "证据 ID": "、".join(dict.fromkeys(filter(None, ids))),
            "裁决": issue.decision_id or "", "裁决依据": decision.reason if decision else "",
        })
    return rows


def score_value(assessment, dimension):
    if dimension == "condition_ids":
        return "、".join(assessment.condition_ids) or "无"
    if dimension == "stance":
        return assessment.stance
    return getattr(assessment.scores, dimension, None)


def score_view(board):
    dimensions = {**DIMENSIONS, "stance": "立场", "condition_ids": "条件"}
    rows = []
    for change in board.deliberation.score_changes if board.deliberation else []:
        changes = [
            f"{dimensions.get(key, key)} {score_value(change.before, key)} → {score_value(change.after, key)}"
            for key in change.changed_dimensions
        ]
        rows.append({
            "方案": change.option_id, "版本": f"v{change.prior_version} → v{change.option_version}",
            "轮次": change.round_number, "角色": ROLE_NAMES[change.role],
            "变动维度": "；".join(changes) or "未变化", "来源 ID": change.source_id or "",
            "原文": change.original_quote or "", "依据引文": change.basis_quote or "",
            "理由": change.reason, "证据 ID": "、".join(change.evidence_ids),
        })
    return rows


def usage_view(calls):
    stages = {}
    for call in calls or ():
        stage = (call.get("task") or "").partition(":")[0]
        row = stages.setdefault(stage, {"阶段": STAGES.get(stage, stage or "未知"),
                                       "调用": 0, "结果复用": 0, "输入": 0, "输出": 0, "缓存输入": 0,
                                       "未计量": 0})
        if call.get("status") == "cached":
            row["结果复用"] += 1
            continue
        usage = call.get("usage") or {}
        if isinstance(usage, str):
            try:
                usage = json.loads(usage)
            except json.JSONDecodeError:
                usage = {}
        if not isinstance(usage, dict):
            usage = {}
        row["调用"] += 1
        row["未计量"] += int(usage.get("prompt_tokens") is None)
        row["输入"] += usage.get("prompt_tokens") or 0
        row["输出"] += usage.get("completion_tokens") or 0
        row["缓存输入"] += call.get("cached_tokens") or cached_tokens(usage)
    for row in stages.values():
        row["缓存命中率"] = f"{row['缓存输入'] / row['输入']:.1%}" if row["输入"] else "—"
    return list(stages.values())


def evidence_view(board: Blackboard | None = None, calls=()):
    board = board or Blackboard(idea="")
    ledger = board.deliberation
    rows, gaps = requirement_view(board)
    usage = usage_view(calls)
    inputs = sum(row["输入"] for row in usage)
    hits = sum(row["缓存输入"] for row in usage)
    return {
        "matrix": rows, "gaps": gaps, "issues": issue_view(board), "scores": score_view(board),
        "tier": (ledger.selected_tier if ledger else None) or "未记录",
        "rationale": ledger.tier_rationale if ledger else "",
        "usage": usage, "hit_rate": f"{hits / inputs:.1%}" if inputs else "—",
    }
