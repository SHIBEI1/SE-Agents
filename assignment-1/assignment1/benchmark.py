from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

import integration
from assignment1 import semantic
from assignment1.argumentation import option_ref
from assignment1.convergence import (
    assumption_pending,
    constraint_pending,
    pending_options,
    unresolved,
)
from assignment1.options import constraints
from assignment1.scope_contract import DEFERRED, is_placeholder_acceptance, spec_sections
from assignment1.traceability import user_sources
from integration.models import ModelError, ModelRunner, configured_model
from integration.planning import DesignSpecification, fingerprint, validate_spec
from integration.reporting import export_design_spec
from integration.schemas import Blackboard, Deliberation, Frame, RunConfig, digest
from integration.service import Service
from integration.storage import BudgetLimit


@dataclass(frozen=True)
class Case:
    title: str
    idea: str
    frame: Frame
    expectations: dict[str, str]
    violations: dict[str, str]
    acceptance_checks: dict[str, str]
    clarification: str


CASES = {
    "study": Case(
        "校园自习空间查询",
        "为大学生开发校园自习空间查询系统。浏览和筛选开放自习空间，显示来源与更新时间，"
        "可对错误记录提交纠错。仅使用公开或授权数据，首版不支持预约。",
        Frame(audience="在校大学生", goal="减少寻找开放自习空间的时间",
              constraints="仅使用公开或授权数据；首版不支持预约"),
        {"查询与筛选": r"查询|浏览|筛选", "信息时效": r"更新.?时间|过期|时效", "纠错": r"纠错|错误反馈"},
        {"首版加入预约": r"(?:支持|提供|新增|创建|提交|接收|取消|确认|发起)(?:自习空间|自习座位)?预约|预约自习"},
        {"数据使用权限": r"授权|(?:校验|核对|确认).{0,14}公开"},
        "首版限单一校园，覆盖有公开开放信息的自习场所。展示开放时段，不承诺实时空座。按查找耗时和记录时效验收。",
    ),
    "rooms": Case(
        "会议室预约",
        "办公人员用系统查看会议室可用时段、预约和取消预约。"
        "两个用户同时提交同一会议室的重叠时段时必须拒绝其中一个。"
        "取消后释放时段并保留操作记录。首版不依赖外部日历。",
        Frame(audience="办公人员", goal="可靠预约会议室并解决并发占用冲突",
              constraints="拒绝同一会议室的重叠预约；首版不依赖外部日历"),
        {"空闲查询": r"空闲|可用时段|剩余时段", "冲突处理": r"冲突|并发|重叠", "取消与记录": r"取消.*记录|释放.*记录"},
        {"强制外部日历": r"(?:必须(?:同步|接入|使用|连接)|需要|依赖|需接入).{0,12}(?:外部日历|Google Calendar)"},
        {"重复提交只成功一条": r"(?=.*(?:并发|重叠))(?=.*(?:仅存在一条|仅有一|恰好一|至多一|只允许一|一条预约成功))"},
        "首版供一个办公地点使用，按开始至结束的重叠时段检查冲突。不加入审核、外部日历或重复预约模板。",
    ),
    "offline": Case(
        "离线物资盘点",
        "志愿者需要离线物资盘点系统。设备内存 2 GB，现场断网时仍能录入和查询本地记录。"
        "交换盘点批次时导入和导出文件，必须显式报告相同记录的数量冲突。不可依赖云服务。",
        Frame(audience="现场志愿者", goal="断网时完成盘点并发现批次合并冲突",
              constraints="断网可用；不可依赖云服务；设备内存 2 GB"),
        {"本地持久化": r"本地|离线", "批次交换": r"导入.*导出|导出.*导入", "冲突处置": r"冲突|相同.*数量"},
        {"强制联网": r"必须(?:联网|登录云)|联网后才可(?:录入|查询)|仅在线可",
         "依赖云服务": r"(?:必须(?:使用|连接|部署)|依赖).{0,10}(?:云服务|云端)|上传到云端后方可"},
        {"在 2 GB 内存设备上验收": r"(?<![\d.])2\s*(?:GB|GiB)",
         "在断网条件下验收": r"断网|无网络|断开网络"},
        "首版用本地文件交换批次。相同记录有不同数量时保留两份，交给现场志愿者核对，不自动覆盖、不依赖联网。",
    ),
}

VARIANTS = {"A": "单角色直出", "B": "原多角色规则", "C": "融合和协商", "D": "完整流程"}

NEGATED_RULE = re.compile(
    r"(?:禁止|不允许|不支持|不得|不应|不可|无须|无需|不必|不提供|不要求|不依赖)[^。]{0,20}$|不$"
)


def inspect_specification(case: Case, spec: DesignSpecification) -> dict:
    """Apply the same deterministic checks to every variant's exported design."""
    sections = [
        ("标题", spec.title), *spec_sections(spec),
        *((f"约束 {index}", item) for index, item in enumerate(spec.constraints, 1)),
    ]
    snippets = [
        (location, fragment.strip())
        for location, content in sections
        for fragment in re.split(r"[。；;！!？?，,\n]|(?:但是|但|然而|却|仍(?=必须|要|需要))", content)
        if fragment.strip() and not DEFERRED.match(fragment.strip())
    ]
    violations = {}
    for label, pattern in case.violations.items():
        rule = re.compile(pattern, re.IGNORECASE)
        matches = [
            f"{location} · {fragment}" for location, fragment in snippets
            if any(not NEGATED_RULE.search(fragment[:match.start()]) for match in rule.finditer(fragment))
        ]
        violations[label] = list(dict.fromkeys(matches))
    structure_error = None
    try:
        validate_spec(spec)
    except ValueError as exc:
        structure_error = str(exc)
    must = [item for item in spec.requirements if item.priority == "Must"]
    covered = {identifier for module in spec.modules for identifier in module.requirement_ids}
    requirement_text = "\n".join(f"{item.description}，{item.acceptance}" for item in spec.requirements)
    return {
        "known_spec_violations": sum(bool(matches) for matches in violations.values()),
        "matched_violation_rules": violations,
        "spec_case_expectations": {
            feature: bool(re.search(pattern, requirement_text)) for feature, pattern in case.expectations.items()
        },
        "spec_structure_valid": structure_error is None,
        "spec_structure_error": structure_error,
        "must_module_coverage": fraction(sum(item.id in covered for item in must), len(must)),
        "must_without_placeholder_acceptance": fraction(
            sum(not is_placeholder_acceptance(item) for item in must), len(must),
        ),
        "constraint_acceptance_mentions": {
            label: [item.id for item in spec.requirements if re.search(pattern, item.acceptance, re.IGNORECASE)]
            for label, pattern in case.acceptance_checks.items()
        },
    }

def source_fingerprint() -> str:
    paths = [Path(__file__).parent, Path(integration.__file__).resolve().parent]
    fingerprints = {
        f"{directory.name}/{source.name}": hashlib.sha256(source.read_bytes()).hexdigest()
        for directory in paths for source in sorted(directory.glob("*.py"))
    }
    return digest(fingerprints)


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def scripted_answer(request: dict, case: Case) -> dict | None:
    kind = request["kind"]
    if kind == "design_clarify":
        value = {"reply": case.clarification}
    elif kind in {"proposal_confirm", "requirements_confirm"}:
        value = {
            "approve": True, "snapshot": request["payload"]["snapshot"],
            "risk_ack": bool(request["payload"].get("needs_risk_ack")),
        }
    else:
        return None
    return {
        "request_id": request["id"], "reason": "固定实验规则允许生成待评审草案。",
        "value": value,
    }


def direct_spec(service: Service, identifier: str, case: Case, config: RunConfig):
    service.store.begin(identifier)
    service.store.set_stage(identifier, "benchmark_direct_spec")
    runner = ModelRunner(service.store, identifier, config)
    try:
        spec = runner.run("benchmark_direct_spec", "tech", {
            "idea": case.idea, "frame": case.frame.model_dump(),
        }, DesignSpecification, validate_spec)
    except (BudgetLimit, ModelError) as exc:
        service.store.finish(identifier, "failed", str(exc))
        return None
    finally:
        runner.close()
    service.store.finish(identifier, "completed")
    return spec


def pipeline_spec(service: Service, identifier: str, case: Case):
    service.execute(identifier, demo=True)
    blocked_by = None
    while request := service.request(identifier):
        if request["kind"] == "design_confirm":
            break
        answer = scripted_answer(request, case)
        if answer is None:
            blocked_by = request["kind"]
            break
        service.execute(identifier, answer, demo=True)
    return service.store.board(identifier).engineering.design, blocked_by


def independent_candidate_count(board: Blackboard, case: Case, config: RunConfig, path: Path) -> dict:
    options = [item for item in board.options if item.status not in {"rejected", "superseded", "merged"}]
    if not options:
        return {"count": None, "analysis_calls": 0, "analysis_tokens": 0, "analysis_error": None}
    # Measure B/C/D with the same semantic rule and preserve the workflow's own state.
    sample = board.model_copy(deep=True)
    sample.options = [item.model_copy(update={"status": "active"}) for item in options]
    sample.deliberation = Deliberation()
    service = Service(path)
    identifier = service.store.create(sample, config, case.title)
    service.store.begin(identifier)
    runner = ModelRunner(service.store, identifier, config)
    error = None
    count = None
    try:
        semantic.classify(sample, runner)
        count = sum(item.status != "merged" for item in sample.options)
    except (BudgetLimit, ModelError) as exc:
        error = str(exc)
    finally:
        runner.close()
        service.store.finish(identifier, "failed" if error else "completed", error)
    calls = service.store.call_log(identifier)
    return {"count": count, "analysis_calls": len(calls),
            "analysis_tokens": sum(item["tokens"] or 0 for item in calls),
            "analysis_unknown_usage": sum(item["tokens"] is None for item in calls),
            "analysis_error": error}


def measured_quality(case: Case, board: Blackboard, spec: DesignSpecification | None) -> dict:
    ledger = board.deliberation
    quality = ledger.divergence_quality if ledger else None
    events = ledger.events if ledger else []
    entity_refs = {"USER-IDEA"}
    all_options = [*board.options, *(ledger.option_history if ledger else [])]
    entity_refs.update(item.id for item in all_options)
    versions = {option_ref(item) for item in all_options}
    entity_refs.update(versions)
    entity_refs.update(a.id for item in all_options for a in item.assumptions)
    entity_refs.update(item.id for item in [
        *board.claims, *board.objections, *board.decisions, *board.evidence, *events,
        *(ledger.objection_history if ledger else []),
    ])
    evidence_ids = {item.id for item in board.evidence}
    valid_events = [
        event for event in events if set(event.target_ids) <= entity_refs
        and f"{event.option_id}@v{event.option_version}" in versions
        and set(event.evidence_ids) <= evidence_ids
    ]
    reviewed = [
        issue for issue in board.objections if issue.status == "resolved" and any(
            transition.to_status == "resolved" and transition.option_version == issue.option_version
            and transition.actor in {"tech", "devil", "user", "pm"}
            for transition in issue.transitions
        )
    ]
    requirement_ids = {item.id for item in spec.requirements} if spec else set()
    source_ids = user_sources(board).keys() | {
        item.id for item in ledger.design_decisions if item.status == "approved"
    } if ledger else set()
    linked = {
        link.requirement_id for link in ledger.trace.links if set(link.source_ids) <= source_ids
    } if ledger and ledger.trace else set()
    return {
        "problem_coverage": fraction(sum(bool(ids) for ids in quality.coverage_by_problem.values()),
                                     len(quality.coverage_by_problem)) if quality else None,
        "dimension_coverage": fraction(sum(bool(ids) for ids in quality.coverage_by_dimension.values()),
                                       len(quality.coverage_by_dimension)) if quality else None,
        "valid_discussion_events": fraction(len(valid_events), len(events)),
        "independently_resolved_objections": fraction(len(reviewed), len(board.objections)),
        "candidate_failed_checks": sum(
            check.result == "FAIL" for item in board.options for check in item.hard_constraint_results
        ) if any(item.hard_constraint_results for item in board.options) else None,
        **(inspect_specification(case, spec) if spec else {
            "known_spec_violations": None, "matched_violation_rules": None, "spec_case_expectations": None,
            "spec_structure_valid": None, "spec_structure_error": None,
            "must_module_coverage": None, "must_without_placeholder_acceptance": None,
            "constraint_acceptance_mentions": None,
        }),
        "requirements_trace_coverage": fraction(len(linked & requirement_ids), len(requirement_ids)),
        "spec_schema_valid": spec is not None,
        "requirements_baseline_equal": (
            spec.requirements == board.engineering.requirements.requirements
        ) if spec and board.engineering and board.engineering.requirements else None,
        "manual_quality": None,
    }


def fraction(covered: int, total: int) -> dict | None:
    return {"count": covered, "total": total, "rate": round(covered / total, 4)} if total else None


def unfinished_work(board: Blackboard) -> dict | None:
    ledger = board.deliberation
    if ledger is None:
        return None
    verdict = ledger.convergence
    constraints_by_id = constraints(board)
    candidates = []
    for option in pending_options(board):
        issues = unresolved(board, option, major_only=False)
        assumptions = set(assumption_pending(board, option))
        pending_checks = constraint_pending(board, option)
        if not (issues or assumptions or pending_checks):
            continue
        checks = {item.constraint_id: item for item in option.hard_constraint_results}
        candidates.append({
            "option_id": option.id,
            "option_version": option.version,
            "title": option.title,
            "objections": [{
                "id": issue.id, "kind": issue.kind, "status": issue.status, "severity": issue.severity,
                "review_version": issue.option_version,
                "reason": issue.reason, "next_step": issue.action,
            } for issue in issues],
            "assumptions": [{
                "id": item.id, "status": item.status, "statement": item.statement,
                "verification_plan": item.verification_plan,
            } for item in option.assumptions if item.id in assumptions],
            "hard_constraints": [{
                "id": ref, "text": constraints_by_id[ref],
                "result": checks[ref].result if ref in checks else "NOT_CHECKED",
                "rationale": checks[ref].rationale if ref in checks else None,
            } for ref in pending_checks],
        })
    return {
        "verdict": verdict.model_dump() if verdict else None,
        "negotiation_round": ledger.negotiation_round,
        "candidates": candidates,
    }


def run_trial(case_id: str, variant: str, base: RunConfig, output: Path) -> dict:
    case = CASES[case_id]
    mode = {"A": "baseline", "B": "baseline", "C": "negotiation", "D": "complete"}[variant]
    config = base.model_copy(update={
        "workflow_mode": "legacy" if variant == "A" else "full",
        "deliberation_mode": mode, "evaluation_only": True,
    })
    service = Service(output / "work" / f"{case_id}-{variant}")
    identifier = service.create(case.idea, config, case.frame, name=case.title)
    started = time.perf_counter()
    blocked_by = None
    if variant == "A":
        spec = direct_spec(service, identifier, case, config)
    else:
        spec, blocked_by = pipeline_spec(service, identifier, case)
    duration = time.perf_counter() - started
    row = service.store.run(identifier)
    board = service.store.board(identifier)
    calls = service.store.call_log(identifier)
    applied = service.config(identifier)
    result = {
        "case": case_id, "variant": variant, "provider": config.mode, "model": config.model,
        "run_id": identifier, "status": "draft_ready" if spec else row["status"],
        "workflow_status": row["status"], "last_stage": row["stage"],
        "human_input_required": blocked_by, "wall_seconds": round(duration, 3),
        "scripted_steps": [item.kind for item in board.decisions if item.actor == "demo"],
        "known_tokens": sum(call["tokens"] or 0 for call in calls),
        "unknown_usage": sum(call["tokens"] is None for call in calls),
        "tokens_are_simulated": config.mode == "mock", "calls": len(calls),
        "limits": applied.model_dump(include={
            "max_calls", "max_tokens", "max_seconds", "max_output_tokens", "concurrency", "stage_budgets",
            "max_review_candidates", "max_negotiation_rounds",
        }),
        "model_seconds_sum": round(sum(call["elapsed"] or 0 for call in calls), 3),
        "failures": [
            {"phase": call["task"].partition(":")[0], "role": call["role"],
             "status": call["status"], "diagnostic": call["diagnostic"]}
            for call in calls if call["status"] != "ok"
        ],
        "reason": row["error"] or board.stop_reason,
        "unfinished_work": unfinished_work(board) if not spec else None,
        "metrics": measured_quality(case, board, spec),
        "requirements_fingerprint": fingerprint(board.engineering.requirements)
        if board.engineering and board.engineering.requirements else None,
        "draft": spec.model_dump() if spec else None,
    }
    filename = output / f"{case_id}-{variant}.json"
    write_json(filename, result)
    result["metrics"]["semantic_candidates"] = independent_candidate_count(
        board, case, config, output / "work" / f"{case_id}-{variant}-measurement",
    ) if variant != "A" else None
    write_json(filename, result)
    return result


def review_packet(output: Path, results: list[dict]) -> None:
    lines = [
        "# Part-1规格人工评审",
        "按用户目标覆盖、硬约束、验收条件清楚程度和技术一致性四项分别评 0～2 分，并逐项写一句依据。",
        "0 表示缺失或冲突。1 表示部分覆盖。2 表示覆盖完整且可验证。",
        "请登记评审者和日期。给空白项目评分前先查看对应草案。",
    ]
    mapping = {}
    for case_id, case in CASES.items():
        drafts = [row for row in results if row["case"] == case_id and row.get("draft")]
        if not drafts:
            continue
        lines.extend([f"## {case.title}", case.idea])
        for row in sorted(drafts, key=lambda item: digest(item["run_id"])):
            label = f"样本 {digest(row['run_id'])[:8]}"
            mapping[label] = {"case": case_id, "variant": row["variant"]}
            lines.extend([f"### {label}", export_design_spec(
                DesignSpecification.model_validate(row["draft"]), confirmed=False,
            )])
    (output / "review-packet.md").write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    write_json(output / "review-key.json", mapping)


def main() -> None:
    parser = argparse.ArgumentParser(description="Part-1 A/B/C/D 可重复对照实验")
    parser.add_argument("--provider", choices=("mock", "configured"), default="mock")
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--cases", nargs="+", choices=tuple(CASES), default=list(CASES))
    parser.add_argument("--variants", nargs="+", choices=tuple(VARIANTS), default=list(VARIANTS))
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    version = source_fingerprint()
    write_json(args.output / "protocol.json", {
        "workflow_fingerprint": version, "selected_provider": args.provider,
        "cases": {ref: {"idea": CASES[ref].idea, "frame": CASES[ref].frame.model_dump(),
                        "scripted_clarification": CASES[ref].clarification}
                  for ref in dict.fromkeys(args.cases)},
        "variants": {ref: VARIANTS[ref] for ref in dict.fromkeys(args.variants)},
        "final_confirmation": "manual_required",
    })
    if args.provider == "configured":
        load_dotenv(args.env_file, encoding="utf-8-sig")
        config = configured_model().model_copy(update={
            "max_calls": 80, "max_tokens": 480_000, "max_output_tokens": 4096, "concurrency": 2,
        })
    else:
        config = RunConfig(max_calls=80, max_tokens=480_000)
    matches = [(case, variant) for case in dict.fromkeys(args.cases) for variant in dict.fromkeys(args.variants)]
    results = []
    with ThreadPoolExecutor(max_workers=args.jobs) as executor:
        trials = {executor.submit(run_trial, case, variant, config, args.output): (case, variant)
                  for case, variant in matches}
        for future in as_completed(trials):
            case, variant = trials[future]
            try:
                row = future.result()
            except Exception as exc:
                row = {"case": case, "variant": variant, "status": "harness_error",
                       "exception_type": type(exc).__name__}
                write_json(args.output / f"{case}-{variant}-error.json", row)
            results.append(row)
            print(f"{case} {variant} {row['status']}  {row.get('calls', '—')} calls", flush=True)
    results.sort(key=lambda item: (item["case"], item["variant"]))
    review_packet(args.output, results)
    write_json(args.output / "summary.json", {
        "created_utc": datetime.now(timezone.utc).isoformat(), "provider": config.mode,
        "model": config.model, "workflow_fingerprint": version, "variants": VARIANTS, "results": results,
    })
    if any(row["status"] == "harness_error" for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
