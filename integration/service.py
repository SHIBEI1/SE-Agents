from __future__ import annotations

import errno
import json
import logging
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from assignment1 import decision_policy, funnel
from assignment1.chat import chat_answer, question_text, structured_reply
from assignment1.complexity_router import route
from assignment1.convergence import (
    DeliberationController,
    candidate_deliberation,
    result,
    signoff_blockers,
    unfinished_ids,
)
from assignment1.exploration import complete_candidate, core_goals
from assignment3.project import project_destination
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from integration.budgets import BUILD_BUDGET, FULL_BUDGET, PHASE_LABELS
from integration.human import validate_answer
from integration.model_routes import resolve_model
from integration.models import ModelError, ModelRunner, configured_model
from integration.planning import Engineering, fingerprint, missing_flow_modules
from integration.schemas import (
    MAX_MODEL_CALLS,
    ROLE_NAMES,
    Blackboard,
    BudgetPhase,
    Deliberation,
    DeliberationPause,
    DesignReference,
    Frame,
    FrameNotes,
    ProjectBuild,
    RunConfig,
    digest,
)
from integration.storage import BudgetLimit, Cancelled, Store
from integration.workflow import Workshop

if sys.platform == "win32":
    import msvcrt as file_locks
else:
    import fcntl as file_locks

logger = logging.getLogger(__name__)


class Busy(RuntimeError):
    pass


class Service:
    def __init__(self, data_dir: Path):
        self.store = Store(data_dir / "workshop.sqlite")
        self.checkpoints = self.store.path.with_name("checkpoints.sqlite")
        self.lockfile = self.store.path.with_suffix(".worker.lock")
        try:
            with self.worker_lock():
                self.store.recover_abandoned()
                self.clean_deleted_checkpoints()
        except Busy:
            pass

    @contextmanager
    def worker_lock(self):
        with self.lockfile.open("a+b") as lock:
            try:
                if sys.platform == "win32":
                    lock.seek(0)
                    file_locks.locking(lock.fileno(), file_locks.LK_NBLCK, 1)
                else:
                    file_locks.flock(lock.fileno(), file_locks.LOCK_EX | file_locks.LOCK_NB)
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
                raise Busy("已有任务在执行，请稍后重试。") from exc
            try:
                yield
            finally:
                if sys.platform == "win32":
                    lock.seek(0)
                    file_locks.locking(lock.fileno(), file_locks.LK_UNLCK, 1)

    @staticmethod
    def _entry(idea, config, reference, light):
        if config.stop_after_design and config.workflow_mode != "full":
            raise ValueError("仅作业一需要从软件想法开始。")
        if config.workflow_mode == "planning":
            return (reference.text if reference else idea), config.model_copy(
                update={"human_funnel": False}
            )
        if not reference:
            return idea, config
        if config.workflow_mode != "full":
            raise ValueError("请使用完整流程或作业二导入设计规格附件。")
        if config.uses_funnel and not light:
            config = config.model_copy(update={"human_funnel": False})
            # Preserve the legacy attachment-only service entry.
            if not idea and not config.stop_after_design:
                return reference.text, config.model_copy(update={"workflow_mode": "planning"})
        return idea or f"根据《{reference.name}》设计项目", config

    def create(
        self,
        idea: str,
        config: RunConfig,
        frame: Frame | None = None,
        *,
        name: str = "",
        frame_hints: FrameNotes | None = None,
        design_reference: DesignReference | None = None,
    ) -> str:
        idea = idea.strip()
        tier, rationale = route(Blackboard(idea=idea, frame=frame, frame_hints=frame_hints,
                                            design_reference=design_reference),
                                config.deliberation_tier)
        light = (tier != "deliberate" and config.workflow_mode == "full"
                 and config.deliberation_mode == "complete" and not config.evaluation_only)
        if light:
            config = config.model_copy(update={"human_funnel": True})
        idea, config = self._entry(idea, config, design_reference, light)
        limit = 60_000 if config.workflow_mode == "planning" else 10_000
        if not 1 <= len(idea) <= limit:
            raise ValueError(f"输入须为 1 到 {limit:,} 个字符。")
        design = None
        if config.workflow_mode == "planning":
            from integration.spec_adapter import imported_design

            design = imported_design(idea)
        if config.mode != "mock":
            runner = ModelRunner(self.store, "preflight", config)
            runner.close()
        engineering = None
        if config.workflow_mode != "legacy":
            if config.workflow_mode == "full":
                updates = {"internal_deliberation": True}
                if "validation_reserve_fraction" not in config.model_fields_set:
                    updates["validation_reserve_fraction"] = FULL_BUDGET["validation_reserve_fraction"]
                if config.uses_funnel:
                    updates.update(decision_policy=True, auto_expand_budget=False)
                elif "decision_policy" not in config.model_fields_set:
                    updates["decision_policy"] = config.deliberation_mode == "complete"
                if "autonomous_intake" not in config.model_fields_set and updates.get(
                    "decision_policy", config.decision_policy,
                ):
                    updates["autonomous_intake"] = True
                config = config.model_copy(update=updates)
            engineering = Engineering(
                design=design,
                source_text=idea if config.workflow_mode == "planning" else "",
                max_parallel=config.max_parallel_tasks,
            )
        return self.store.create(
            Blackboard(
                idea=design.title if design else idea, frame=frame, frame_hints=frame_hints, engineering=engineering,
                design_reference=design_reference,
                deliberation=Deliberation(
                    selected_tier=tier if light else "deliberate",
                    tier_rationale=rationale if light or tier == "deliberate" else "沿用对照实验路径",
                    delegated_decisions=config.decision_policy, issue_limit=config.max_issue_revisions) if config.workflow_mode == "full"
                and config.deliberation_mode != "baseline" else None,
            ),
            config, name,
        )

    @staticmethod
    def can_build(run: dict, board: Blackboard) -> bool:
        if not board.technical_report or board.project_build:
            return False
        engineering = board.engineering
        if engineering is None:
            return run["status"] in {"completed", "partial"}
        return (
            run["status"] == "completed" and engineering.design is not None
            and engineering.design_approval == fingerprint(engineering.design)
            and (engineering.requirements is None or
                 engineering.requirements_approval == fingerprint(engineering.requirements))
            and engineering.plan is not None
            and engineering.plan_approval == fingerprint(engineering.plan)
        )

    def create_build(
        self, source_id: str, revision: int, directory: str, *, verify_locally: bool = False,
        build_max_calls: int | None = None, use_source_config: bool = False,
        build_max_tokens: int | None = None, token_price_per_million: float | None = None,
    ) -> str:
        source = self.store.run(source_id)
        if source["revision"] != revision:
            raise ValueError("报告版本已更新，请刷新后重新确认。")
        board = self.store.board(source_id, revision)
        if not self.can_build(source, board):
            raise ValueError("请先生成并审阅技术报告，完整流程还需确认设计规格和任务计划。")
        directory = str(project_destination(directory))
        config = RunConfig.model_validate({
            **(self.config(source_id) if use_source_config else configured_model()).model_dump(),
            "max_output_tokens": 8192, "build_max_calls": build_max_calls,
            "build_max_tokens": build_max_tokens, "token_price_per_million": token_price_per_million,
        })
        board.project_build = ProjectBuild(
            source_run_id=source_id,
            design_fingerprint=board.engineering.design_approval if board.engineering else None,
            plan_fingerprint=board.engineering.plan_approval if board.engineering else None,
            source_revision=revision,
            report_hash=digest(board.technical_report.model_dump()),
            source_name=source["name"],
            source_report_partial=source["status"] == "partial",
            directory=directory,
            verify_locally=verify_locally,
        )
        board.outcome = None
        board.stop_reason = None
        board.budget_pause = None
        return self.store.create(board, config, f"{source['name'][:50]}－项目构建")

    def create_planning(self, source_id: str, revision: int) -> str:
        source = self.store.run(source_id)
        if source["revision"] != revision:
            raise ValueError("报告版本已更新，请刷新后重新选择。")
        board = self.store.board(source_id, revision)
        if board.deliberation and board.deliberation.convergence and (
            board.deliberation.convergence.status == "CONDITIONAL"
        ):
            raise ValueError("条件性方案尚不能进入任务编排。")
        if not board.technical_report:
            raise ValueError("请先生成技术报告。")
        text = "\n\n".join(
            f"## {title}\n{body}" for title, body in board.technical_report.sections.items()
        )
        config = configured_model().model_copy(update={
            "workflow_mode": "planning",
            "max_output_tokens": 8192,
        })
        return self.create(text, config, name=f"{source['name'][:45]}－任务编排")

    def delete_run(self, run_id: str) -> None:
        with self.worker_lock():
            self.store.recover_abandoned()
            self.store.delete(run_id)
            self.clean_deleted_checkpoints()

    def clean_deleted_checkpoints(self) -> None:
        pending = self.store.pending_checkpoint_deletions()
        if not pending:
            return
        try:
            with SqliteSaver.from_conn_string(str(self.checkpoints)) as checkpointer:
                for run_id in pending:
                    checkpointer.delete_thread(run_id)
                    self.store.checkpoint_deleted(run_id)
        except sqlite3.Error:
            logger.warning("任务已移除，检查点将在下次启动任务时继续清理。", exc_info=True)

    def estimate_stage_cost(self, run_id: str | None, action: str, *, config=None) -> dict:
        """Preview the active provider configuration without reserving a call."""
        if action not in {"start", "full", "build"}:
            raise ValueError("未知的用量核对操作")
        build = action == "build"
        if config is None:
            config = self.config(run_id) if run_id else configured_model()
            if build and run_id and config.mode != "mock":
                config = configured_model()
        if build:
            roles = ["tech", "devil"]
            stages = ["构建澄清", "文件规划与生成", "独立审查", "验收与修复"]
            initial = config.build_max_calls
        else:
            roles = list(ROLE_NAMES)
            stages = ["问题定义与方案论证", "评分与签署", "需求和设计规格", "技术报告与任务编排"]
            if config.stop_after_design:
                stages = stages[:2] + ["需求与技术报告", "确认设计规格"]
            if config.workflow_mode == "planning":
                stages = ["导入并确认设计规格", "任务拆解与评审", "执行编排"]
            initial = config.max_calls
        automatic = config.auto_expand_budget is True
        draft = resolve_model(config, "DRAFT").name
        review = resolve_model(config, "REVIEW").name
        code = resolve_model(config, "CODE").name
        models = {r: " / ".join(dict.fromkeys([draft, review])) for r in roles}
        if build:
            models = {"tech": " / ".join(dict.fromkeys([draft, code])), "devil": review}
        return {"stages": stages, "roles": roles, "models": models,
                "initial_calls": initial, "max_calls": MAX_MODEL_CALLS if automatic and initial and not build else initial}

    def run_metrics(self, run_id: str) -> dict:
        board = self.store.board(run_id)
        run = self.store.run(run_id)
        config = self.config(run_id)
        ledger = board.deliberation
        stages = self.store.stage_metrics(run_id)
        issues = board.objections
        if ledger and ledger.frozen_option:
            issues = [o for o in issues if o.option_id == ledger.frozen_option]
        outcome = run["status"].upper()
        if board.budget_pause or (ledger and ledger.convergence and ledger.convergence.status == "BUDGET_EXHAUSTED"):
            outcome = "BUDGET_EXHAUSTED"
        elif outcome == "WAITING_INPUT":
            outcome = "NEEDS_USER_DECISION"
        elif outcome == "PARTIAL":
            outcome = "BLOCKED"
        elif outcome == "COMPLETED":
            if any(o.blocking_level == "P0" and o.status not in {"resolved", "rejected"} for o in issues):
                outcome = "BLOCKED"
            elif any(o.status in {"deferred", "adjudicated"} for o in issues) or (
                ledger and ledger.funnel_state and ledger.funnel_state.deferred_features
            ):
                outcome = "COMPLETED_WITH_DEFERRED_ITEMS"
        inputs = sum(s["input_tokens"] for s in stages.values())
        hits = sum(s["cached_tokens"] for s in stages.values())
        return {
            "prompt_cache_hit_rate": hits / inputs if inputs else 0.0,
            "budget": config.model_dump(include={
                *FULL_BUDGET, "stage_budgets", "max_seconds", "max_output_tokens",
                "build_max_calls", "build_max_tokens", "token_price_per_million",
            }),
            "estimated_cost_cny": (sum(s["tokens"] for s in stages.values()) * config.token_price_per_million
                                   / 1_000_000 if config.token_price_per_million else None),
            "estimated": config.mode == "mock", "stages": stages,
            "roles": self.store.stage_metrics(run_id, by_role=True),
            "totals": {key: sum(s[key] for s in stages.values())
                       for key in ("calls", "input_tokens", "output_tokens", "tokens", "unmetered", "cached_tokens")},
            "cache_hits": sum(a["kind"] == "cache_hit" for a in self.store.activities(run_id)),
            "review_reuse": len(ledger.review_reuse) if ledger else 0,
            "duplicates": sum(len(o.reports) for o in board.objections),
            "rounds": ledger.negotiation_round if ledger else 0,
            "human_decisions": sum(d.actor == "human" for d in board.decisions),
            "outcome": outcome, "reason": board.stop_reason or run["error"] or run["status"],
        }

    def config(self, run_id: str) -> RunConfig:
        raw = json.loads(self.store.run(run_id)["config"])
        # Before optional ceilings, null build fields meant the fixed build allowance.
        if "budget_version" not in raw:
            for key, value in BUILD_BUDGET.items():
                raw["build_" + key] = raw.get("build_" + key) or value
        return RunConfig.model_validate(raw)

    @staticmethod
    def graph_config(run_id: str, config: RunConfig) -> dict:
        return {
            "configurable": {"thread_id": run_id},
            "max_concurrency": config.concurrency,
            "recursion_limit": 80,
        }

    @staticmethod
    def pending(snapshot) -> dict | None:
        return snapshot.interrupts[0].value if snapshot.interrupts else None

    def request(self, run_id: str) -> dict | None:
        if self.store.run(run_id)["status"] != "waiting_input":
            return None
        with SqliteSaver.from_conn_string(str(self.checkpoints)) as checkpointer:
            graph = Workshop(self.store, None).build(checkpointer)
            return self.pending(graph.get_state(self.graph_config(run_id, self.config(run_id))))

    @staticmethod
    def can_reopen_problem(run: dict, board: Blackboard) -> bool:
        if run["status"] != "partial" or run["stage"] != "problem_gate":
            return False
        ledger = board.deliberation
        return bool(
            ledger and ledger.problem_question and ledger.convergence
            and ledger.convergence.status == "HUMAN_REQUIRED"
            and not (board.decisions and board.decisions[-1].kind == "stop")
        )

    @staticmethod
    def can_recheck_coverage(run: dict, board: Blackboard) -> bool:
        ledger = board.deliberation
        if not (run["status"] == "partial" and run["stage"] == "divergence_gate"
                and board.outcome == "partial" and ledger and ledger.delegated_decisions
                and not ledger.problem_question and ledger.divergence_quality
                and ledger.divergence_quality.missing_problem_ids
                and ledger.convergence and ledger.convergence.status == "STAGNATED"):
            return False
        return bool(core_goals(board)) and any(
            complete_candidate(option) and candidate_deliberation(board, option).scoring_eligible
            for option in board.options
        )

    @staticmethod
    def can_recover_report(run: dict, board: Blackboard) -> bool:
        eng = board.engineering
        return bool(run["status"] == "partial" and run["stage"].startswith("report_")
                    and eng and eng.requirements and eng.requirements_approval == fingerprint(eng.requirements)
                    and not eng.design and funnel.state(board) and not board.deliberation.pause
                    and (board.stop_reason or "").startswith("冻结范围校验未通过"))

    @staticmethod
    def can_recover_plan(run: dict, board: Blackboard) -> bool:
        return bool(run["status"] == "partial" and run["stage"] == "task_decompose"
                    and funnel.state(board) and board.engineering and board.engineering.design_approval
                    and not board.engineering.plan and not board.deliberation.pause
                    and (board.stop_reason or "").startswith("冻结范围校验未通过"))

    @staticmethod
    def can_recover_requirements(run: dict, board: Blackboard) -> bool:
        f = funnel.state(board)
        return bool(run["status"] == "partial"
                    and f and f.scope_frozen and board.proposal and board.engineering
                    and board.engineering.requirements and not board.engineering.requirements_approval
                    and not board.deliberation.pause and board.stop_reason
                    and (f.spec_status == "BLOCKED" or board.stop_reason.startswith("冻结范围校验未通过"))
                    and (run["stage"] in {"requirements_spec", "scope_validate"}
                         or (run["stage"] == "recover_requirements"
                             and missing_flow_modules(board.engineering.requirements)
                             and RunConfig.model_validate_json(run["config"]).max_scope_repairs)))

    @staticmethod
    def can_reopen_conditional(run: dict, board: Blackboard) -> bool:
        if (run["status"] != "partial" or run["stage"] != "requirements_confirm"
                or board.outcome != "partial" or not board.proposal or not board.engineering
                or not board.deliberation or not board.deliberation.convergence):
            return False
        spec = board.engineering.requirements
        last = board.decisions[-1] if board.decisions else None
        return bool(
            board.deliberation.convergence.status == "CONDITIONAL"
            and spec and spec.decision_context and spec.decision_context.execution_status == "conditional"
            and board.engineering.requirements_approval == fingerprint(spec)
            and last and last.kind == "requirements_confirm" and last.value.get("approve") is True
        )

    @staticmethod
    def can_recheck_practical(run: dict, board: Blackboard, config: RunConfig) -> bool:
        return bool(
            config.uses_practical_review and run["status"] == "partial"
            and run["stage"] in {"convergence_check", "signoff"}
            and board.deliberation and board.deliberation.delegated_decisions
            and (any(decision_policy.optional_claim(board, option, issue)
                     for option in board.options for issue in board.objections)
                 or (board.deliberation.review_policy_version < 2
                     and any(issue.hard_block_quote for issue in board.objections)))
        )

    @staticmethod
    def can_review_reserve(run: dict, board: Blackboard) -> bool:
        return bool(
            run["status"] == "partial" and run["stage"] == "convergence_check"
            and board.deliberation and board.deliberation.delegated_decisions
            and board.deliberation.convergence
            and board.deliberation.convergence.status == "STAGNATED"
            and Workshop.reserve_candidates(board)
        )

    @staticmethod
    def can_reopen_signoff(run: dict, board: Blackboard) -> bool:
        if not (run["status"] == "partial" and run["stage"] == "signoff"
                and board.stop_reason == "报告的硬性缺陷未通过本版本最终审查。"
                and board.deliberation and board.deliberation.delegated_decisions and board.proposal):
            return False
        return any(
            issue.option_id == board.proposal.option_id
            and issue.option_version == board.proposal.option_version
            and issue.kind == "factual" and issue.status == "awaiting_evidence"
            for issue in board.objections
        )

    @staticmethod
    def resumable_pause(run: dict, board: Blackboard, config: RunConfig) -> DeliberationPause | None:
        if run["status"] != "partial":
            return None
        def scoped(pause):
            if board.project_build and pause.kind in {"tokens", "calls"} and not pause.phase:
                return pause.model_copy(update={"build": True})
            return pause

        if board.budget_pause:
            return scoped(board.budget_pause)
        verdict = board.deliberation.convergence if board.deliberation else None
        if board.deliberation and (not verdict or verdict.status != "BUDGET_EXHAUSTED"):
            return None
        if board.deliberation and board.deliberation.pause:
            return scoped(board.deliberation.pause)
        # Historical runs recorded the stop cause only in the blackboard message.
        for phase, limit in config.stage_budgets.items():
            if limit.max_tokens is not None and board.stop_reason == f"{PHASE_LABELS[phase]}阶段剩余 Token 预算不足。":
                return DeliberationPause(kind="tokens", phase=phase)
            if limit.max_calls is not None and board.stop_reason == f"{PHASE_LABELS[phase]}阶段的模型请求次数已达上限。":
                return DeliberationPause(kind="calls", phase=phase)
        kind = {
            "达到运行时间上限。": "seconds",
            "达到模型请求次数上限。": "calls",
            "剩余 Token 预算不足以启动下一次请求。": "tokens",
            "已达到协商轮次上限。": "rounds",
        }.get(board.stop_reason)
        return scoped(DeliberationPause(kind=kind)) if kind and (kind != "rounds" or board.deliberation) else None

    @staticmethod
    def resumable_token_phase(run: dict, board: Blackboard, config: RunConfig) -> BudgetPhase | None:
        pause = Service.resumable_pause(run, board, config)
        return pause.phase if pause and pause.kind == "tokens" else None

    @staticmethod
    def limit_field(pause: DeliberationPause) -> str:
        return "max_negotiation_rounds" if pause.kind == "rounds" else f"max_{pause.kind}"

    @staticmethod
    def resume_bounds(pause: DeliberationPause, config: RunConfig) -> tuple[int, int | None]:
        field = Service.limit_field(pause)
        if pause.build:
            return getattr(config, "build_" + field) or BUILD_BUDGET[field], None
        if pause.phase:
            maximum = getattr(config, field)
            if maximum is None and pause.kind == "calls":
                maximum = MAX_MODEL_CALLS
            return getattr(config.stage_budgets[pause.phase], field), maximum
        maximum = next(
            (item.le for item in RunConfig.model_fields[field].metadata if hasattr(item, "le")), None,
        )
        return getattr(config, field), maximum

    @staticmethod
    def extend_budget(pause: DeliberationPause, config: RunConfig, new_limit: int) -> tuple[RunConfig, str]:
        old_limit, maximum = Service.resume_bounds(pause, config)
        if type(new_limit) is not int or new_limit <= old_limit or (maximum is not None and new_limit > maximum):
            raise ValueError("新上限须高于旧上限，且不得超过整个任务或配置允许的上限。")
        field = Service.limit_field(pause)
        data = config.model_dump()
        if pause.phase:
            data["stage_budgets"][pause.phase][field] = new_limit
            if pause.kind == "tokens":
                data["stage_budgets"][pause.phase]["use_unspent_tokens"] = False
        else:
            data["build_" + field if pause.build else field] = new_limit
        scope = PHASE_LABELS[pause.phase] if pause.phase else "构建" if pause.build else "任务"
        label = {"tokens": "Token", "calls": "请求次数", "seconds": "运行秒数", "rounds": "协商轮次"}[pause.kind]
        return RunConfig.model_validate(data), f"{scope}{label}上限由 {old_limit:,} 调整为 {new_limit:,}，已用量保留。"

    def execute(self, run_id: str, answer: dict | None = None, **options) -> dict:
        # The UI supplies chat=None for a plain resume. An absent reply must
        # not suppress the automatic recovery of an existing budget pause.
        if options.get("chat") is None:
            options.pop("chat", None)
        config = self.config(run_id)
        automatic = config.auto_expand_budget is True
        unchanged = 0
        previous_calls = sum(call["status"] == "ok" for call in self.store.call_log(run_id))
        # Historical budget pauses can be resumed through the same entry point.
        row = self.store.run(run_id)
        pause = self.resumable_pause(row, self.store.board(run_id), config)
        if automatic and pause and not answer and not options and pause.kind in {"calls", "tokens", "seconds"}:
            options = self.automatic_budget_options(row, pause, config)
            if not options:
                return row
        while True:
            row = self._execute_once(run_id, answer, **options)
            if not automatic:
                return row
            config = self.config(run_id)
            pause = self.resumable_pause(row, self.store.board(run_id), config)
            if not pause or pause.kind not in {"calls", "tokens", "seconds"}:
                return row
            log = self.store.call_log(run_id)
            failures = []
            for call in reversed(log):
                if call["status"] == "ok":
                    break
                failures.append(call)
            if len(failures) >= 3 and all(
                call["diagnostic"] in {"连接错误", "请求超时"} for call in failures[:3]
            ):
                saved = self.store.board(run_id)
                saved.stop_reason = "模型接口连续连接失败或超时，已停止自动扩容。进度已保存，请待接口恢复后继续。"
                with self.worker_lock():
                    self.store.publish(run_id, row["revision"], "budget", saved, finish_partial=True)
                self.store.activity(run_id, saved.stop_reason)
                return self.store.run(run_id)
            calls = sum(call["status"] == "ok" for call in log)
            unchanged = unchanged + 1 if calls == previous_calls else 0
            previous_calls = calls
            if unchanged >= 4:
                self.store.activity(run_id, "自动恢复未产生新的有效模型结果，停止重试以避免空转。")
                return row
            options = self.automatic_budget_options(row, pause, config)
            if not options:
                return row
            answer = None

    def automatic_budget_options(self, row: dict, pause: DeliberationPause, config: RunConfig) -> dict:
        if pause.build and config.auto_expand_budget is not True:
            return {}
        old, maximum = self.resume_bounds(pause, config)
        if maximum is not None and old >= maximum:
            if pause.phase:
                task_pause = DeliberationPause(kind=pause.kind)
                task_old, task_maximum = self.resume_bounds(task_pause, config)
                if task_old is not None and (task_maximum is None or task_old < task_maximum):
                    target = task_old + max(8, task_old // 2)
                    if task_maximum is not None:
                        target = min(target, task_maximum)
                    updated, note = self.extend_budget(task_pause, config, target)
                    with self.worker_lock():
                        self.store.update_budget(row["id"], row["revision"], updated, "自动恢复：" + note)
                    return self.automatic_budget_options(row, pause, updated)
            if maximum is not None and old >= maximum:
                self.store.activity(row["id"], "已达到配置允许的请求总数上限，自动恢复停止。")
                return {}
        increment = {"calls": max(8, old // 2), "tokens": max(50_000, old // 2), "seconds": 900}[pause.kind]
        target = min(old + increment, maximum) if maximum is not None else old + increment
        return {"budget_revision": row["revision"], "resume_limit": target}

    def _execute_once(
        self,
        run_id: str,
        answer: dict | None = None,
        *,
        demo: bool = False,
        reopen: dict | None = None,
        chat: tuple[str, str] | None = None,
        budget_revision: int | None = None,
        stage_token_limit: int | None = None,
        resume_limit: int | None = None,
    ) -> dict:
        if answer is not None and chat is not None:
            raise ValueError("每次只提交一条回复。")
        if chat is not None and not 1 <= len(chat[1].strip()) <= 2400:
            raise ValueError("回复须为 1 到 2400 个字符。")
        if (stage_token_limit is not None or resume_limit is not None) and budget_revision is None:
            raise ValueError("调整上限前，请先确认停机版本。")
        if stage_token_limit is not None and resume_limit is not None:
            raise ValueError("每次只调整一项上限。")
        if budget_revision is not None and (answer is not None or chat is not None):
            raise ValueError("恢复预算与提交回复须分别执行。")
        with self.worker_lock():
            self.store.recover_abandoned()
            self.clean_deleted_checkpoints()
            row = self.store.run(run_id)
            config = self.config(run_id)
            pause = None
            budget_note = None
            if budget_revision is not None:
                if row["revision"] != budget_revision:
                    raise ValueError("任务版本已更新，请刷新后再恢复。")
                saved = self.store.board(run_id, row["revision"])
                pause = self.resumable_pause(row, saved, config)
                if pause is None:
                    raise ValueError("当前任务没有可恢复的限额停机。")
                if stage_token_limit is not None:
                    if pause.kind != "tokens" or not pause.phase:
                        raise ValueError("当前停机与阶段 Token 上限无关。")
                    resume_limit = stage_token_limit
                if pause.kind == "graph_steps":
                    if resume_limit is not None:
                        raise ValueError("图执行步数停机可直接从检查点继续。")
                elif resume_limit is not None:
                    config, budget_note = self.extend_budget(pause, config, resume_limit)
                elif not (pause.kind == "tokens" and (pause.phase or row["stage"] in {"plan_review", "plan_repair"})) and not (
                    pause.kind == "rounds" and config.max_negotiation_rounds > saved.deliberation.negotiation_round
                ):
                    raise ValueError("请提高触发停机的上限后继续。")
            reopen_problem = recheck_coverage = reopen_conditional = review_reserve = reopen_signoff = False
            recheck_practical = recover_spec = recover_plan = recover_report = False
            if row["status"] == "partial":
                saved = self.store.board(run_id, row["revision"])
                recheck_practical = self.can_recheck_practical(row, saved, config)
                reopen_problem = self.can_reopen_problem(row, saved)
                recheck_coverage = self.can_recheck_coverage(row, saved)
                recover_report = self.can_recover_report(row, saved)
                recover_plan = self.can_recover_plan(row, saved)
                recover_spec = self.can_recover_requirements(row, saved)
                reopen_conditional = self.can_reopen_conditional(row, saved)
                review_reserve = self.can_review_reserve(row, saved)
                reopen_signoff = self.can_reopen_signoff(row, saved)
            if reopen is not None:
                if (not isinstance(reopen, dict) or not config.uses_funnel or demo or answer or chat or budget_revision is not None
                        or row["revision"] != reopen.get("revision")
                        or row["status"] not in {"waiting_input", "partial"}):
                    raise ValueError("重新开放申请须绑定当前待确认或阻塞的冻结版本")
                saved = self.store.board(run_id)
                if self.resumable_pause(row, saved, config):
                    raise ValueError("请先恢复保存的预算检查点")
                change = funnel.change_request(saved, reopen, config.max_reopens)
                recheck_practical = reopen_problem = recheck_coverage = review_reserve = False
                reopen_conditional = reopen_signoff = recover_spec = recover_plan = recover_report = False
            reopen_proposal = reopen_conditional or reopen_signoff
            if reopen is None and not (recover_report or recover_plan or recover_spec or recheck_practical or reopen_problem or recheck_coverage or reopen_proposal or review_reserve or pause) and row["status"] not in {
                "queued", "waiting_input", "failed", "interrupted",
            }:
                raise ValueError("该运行已结束。")
            if demo and config.mode != "mock" and not config.evaluation_only:
                raise ValueError("演示决策仅用于模拟模式。")
            runner = ModelRunner(
                self.store, run_id, config,
                resuming=bool(pause or recheck_practical or recheck_coverage or reopen_proposal or review_reserve)
                or row["status"] in {"failed", "interrupted"},
            )
            try:
                with SqliteSaver.from_conn_string(str(self.checkpoints)) as checkpointer:
                    graph = Workshop(self.store, runner).build(checkpointer)
                    graph_config = self.graph_config(run_id, config)
                    snapshot = graph.get_state(graph_config)
                    if reopen is not None:
                        pending = self.pending(snapshot)
                        if snapshot.values["revision"] != row["revision"] or (
                            pending and pending["kind"] not in {"proposal_confirm", "requirements_confirm",
                                                               "design_confirm", "plan_confirm"}
                        ):
                            raise ValueError("当前检查点不接受变更申请")
                        graph.update_state(graph_config, {
                            "change": change, "return_stage": pending["kind"] if pending else "__end__",
                        }, as_node="reopen_entry")
                        snapshot = graph.get_state(graph_config)
                    if pause:
                        checkpoint = self.store.budget_checkpoint_revision(run_id, row["revision"])
                        round_pause = pause.kind == "rounds"
                        valid_route = (
                            snapshot.next in {(), ("respond",)} and not self.pending(snapshot)
                            if round_pause else bool(snapshot.next) and checkpoint != row["revision"]
                        )
                        if not valid_route or snapshot.values.get("revision") != checkpoint:
                            raise ValueError("没有找到本次停机的可恢复检查点。")
                        if budget_note:
                            self.store.update_budget(run_id, row["revision"], config, budget_note)
                        if round_pause and not snapshot.next:
                            graph.update_state(
                                graph_config, {"halt": False, "revise": True, "round_in_progress": False},
                                as_node="convergence_check",
                            )
                            snapshot = graph.get_state(graph_config)
                    if recheck_practical:
                        if (answer is not None or chat is not None or self.pending(snapshot) or snapshot.next
                                or snapshot.values.get("revision") != row["revision"]):
                            raise ValueError("未找到可重新核对非关键验证条件的检查点。")
                        graph.update_state(
                            graph_config, {"halt": False, "revise": False, "hard_repair": False,
                                           "round_in_progress": False, "review_reserve": False,
                                           "negotiation_budget_stop": False, "review_targets": []},
                            as_node="review_revision",
                        )
                        snapshot = graph.get_state(graph_config)
                        review_reserve = reopen_proposal = False
                    if reopen_problem and not snapshot.next and not self.pending(snapshot):
                        if answer is not None or chat is not None or snapshot.values.get("revision") != row["revision"]:
                            raise ValueError("请先重新打开当前任务的范围确认。")
                        graph.update_state(
                            graph_config, {"halt": False, "revise": False}, as_node="problem_definition",
                        )
                        snapshot = graph.get_state(graph_config)
                    if review_reserve:
                        if (answer is not None or chat is not None or self.pending(snapshot)
                                or snapshot.values.get("revision") != row["revision"]
                                or snapshot.next not in ((), ("review_reserve",))):
                            raise ValueError("未找到可继续审查备选方案的检查点。")
                        if not snapshot.next:
                            graph.update_state(
                                graph_config, {"halt": False, "revise": False, "review_reserve": True},
                                as_node="convergence_check",
                            )
                            snapshot = graph.get_state(graph_config)
                    if recheck_coverage:
                        if (answer is not None or chat is not None or self.pending(snapshot)
                                or snapshot.values.get("revision") != row["revision"]
                                or snapshot.next not in ((), ("divergence_gate",))):
                            raise ValueError("未找到可重新检查目标覆盖的检查点。")
                        if not snapshot.next:
                            graph.update_state(
                                graph_config, {"halt": False, "negotiated": False, "coverage_recheck": True},
                                as_node="feasibility_gate",
                            )
                            snapshot = graph.get_state(graph_config)
                    if recover_report:
                        if (answer is not None or chat is not None or self.pending(snapshot)
                                or snapshot.values.get("revision") != row["revision"] or snapshot.next):
                            raise ValueError("未找到可恢复的技术报告检查点。")
                        graph.update_state(graph_config, {"halt": False, "revise": False, "plan_action": ""},
                                           as_node="requirements_confirm")
                        snapshot = graph.get_state(graph_config)
                    if recover_plan:
                        if (answer is not None or chat is not None or self.pending(snapshot)
                                or snapshot.values.get("revision") != row["revision"] or snapshot.next):
                            raise ValueError("未找到可恢复的任务拆分检查点。")
                        graph.update_state(graph_config, {"halt": False, "revise": False, "plan_action": ""},
                                           as_node="design_confirm")
                        snapshot = graph.get_state(graph_config)
                    if recover_spec:
                        if (answer is not None or chat is not None or self.pending(snapshot)
                                or snapshot.values.get("revision") != row["revision"] or snapshot.next):
                            raise ValueError("未找到可复查的需求规格检查点。")
                        graph.update_state(graph_config, {"recovering_spec": True, "halt": False},
                                           as_node="requirements_spec")
                        snapshot = graph.get_state(graph_config)
                    if reopen_proposal:
                        if (answer is not None or chat is not None or self.pending(snapshot)
                                or snapshot.values.get("revision") != row["revision"]
                                or snapshot.next not in ((), ("proposal_confirm",))):
                            raise ValueError("未找到可补充待验证条件的检查点。")
                        if not snapshot.next:
                            graph.update_state(
                                graph_config, {"halt": False, "revise": False, "hard_repair": False,
                                               "reopened_conditional": True}, as_node="signoff",
                            )
                            snapshot = graph.get_state(graph_config)
                    request = self.pending(snapshot)
                    if (request and request["kind"] == "proposal_confirm"
                            and request["payload"].get("approval_blocked") and config.uses_practical_review
                            and answer is None and chat is None):
                        saved = self.store.board(run_id)
                        option = next(item for item in saved.options if item.id == saved.proposal.option_id)
                        verdict = DeliberationController(config).evaluate(saved, option, signed=True)
                        if verdict.status in {"CONVERGED", "ADJUDICATED", "CONDITIONAL"} and not signoff_blockers(saved, option):
                            saved.deliberation.convergence = verdict
                            saved.proposal_review_issues = [] if verdict.status != "CONDITIONAL" else [verdict.reason]
                            revision = self.store.publish(run_id, row["revision"], "signoff", saved)
                            graph.update_state(graph_config, {"revision": revision, "halt": False,
                                                             "hard_repair": False, "revise": False}, as_node="signoff")
                            snapshot = graph.get_state(graph_config)
                            request = self.pending(snapshot)
                    saved_build_answer = None
                    if request:
                        self.store.add_chat_message(
                            run_id, request["id"], "question", question_text(request)
                        )
                        answer_key = f"build_answer:{request['id']}"
                        if request["kind"] == "project_review_clarify":
                            # A failed LangGraph node can still expose its original interrupt.
                            saved_build_answer = self.store.cached(run_id, answer_key)
                        if answer is None and chat is None and saved_build_answer is None:
                            if pause:
                                # A budget stop during chat parsing leaves the human interrupt in place.
                                self.store.publish(run_id, row["revision"], "budget", self.store.board(
                                    run_id, snapshot.values["revision"],
                                ))
                            self.store.finish(run_id, "waiting_input")
                            return self.store.run(run_id)
                        if chat is not None and chat[0] != request["id"]:
                            raise ValueError("问题已更新，请刷新后回答当前问题。")
                        if answer is not None:
                            validate_answer(request, answer)
                    elif answer is not None or chat is not None:
                        raise ValueError("当前阶段没有等待中的人工请求。")
                    elif not snapshot.values:
                        event = {"run_id": run_id, "revision": 0}
                    elif snapshot.next:
                        event = None
                    else:
                        board = self.store.board(run_id)
                        if board.outcome is None:
                            raise RuntimeError("找不到可继续的图检查点。")
                        self.store.finish(run_id, board.outcome)
                        return self.store.run(run_id)

                    self.store.begin(run_id)
                    try:
                        if request:
                            if chat is not None:
                                request_id, message = chat
                                message = message.strip()
                                self.store.add_chat_message(run_id, request_id, "user", message)
                                replies = [
                                    row["content"]
                                    for row in self.store.chat_messages(run_id)
                                    if row["request_id"] == request_id and row["kind"] == "user"
                                ]
                                try:
                                    answer = chat_answer(request, message, replies, runner)
                                except ValueError as exc:
                                    self.store.add_chat_message(
                                        run_id, request_id, "assistant", str(exc)
                                    )
                                    self.store.finish(run_id, "waiting_input")
                                    return self.store.run(run_id)
                            elif answer is not None:
                                self.store.add_chat_message(
                                    run_id, request["id"], "user", structured_reply(answer)
                                )
                            if answer is None:
                                resumed_answer = json.loads(saved_build_answer)
                            else:
                                resumed_answer = {
                                    "request_id": answer["request_id"],
                                    "value": answer["value"],
                                    "reason": answer["reason"].strip(),
                                    "actor": "demo" if demo else "human",
                                    "answered_at": time.time(),
                                }
                                if request["kind"] == "project_review_clarify":
                                    self.store.cache(
                                        run_id, answer_key, json.dumps(resumed_answer, ensure_ascii=False),
                                    )
                            event = Command(resume=resumed_answer)
                        graph.invoke(event, graph_config, durability="sync")
                        board = self.store.board(run_id)
                        pending = self.pending(graph.get_state(graph_config))
                        if pending:
                            self.store.add_chat_message(
                                run_id, pending["id"], "question", question_text(pending)
                            )
                            self.store.finish(run_id, "waiting_input")
                        elif board.outcome:
                            self.store.finish(run_id, board.outcome)
                        else:
                            raise RuntimeError("流程结束但未保存结果。")
                    except funnel.BaselineViolation as exc:
                        # Use the last stored revision. Never persist an agent's attempted replacement.
                        current = self.store.run(run_id)["revision"]
                        board = self.store.board(run_id, current)
                        if f := funnel.state(board):
                            f.spec_status = "BLOCKED"
                            funnel.record_issue(board, "baseline", "BASELINE_INTEGRITY", str(exc))
                            board.outcome, board.stop_reason = "partial", str(exc)
                            self.store.publish(run_id, current, "scope_integrity", board)
                        self.store.finish(run_id, "failed", str(exc))
                    except (BudgetLimit, GraphRecursionError) as exc:
                        current = self.store.run(run_id)["revision"]
                        board = self.store.board(run_id, current)
                        if isinstance(exc, GraphRecursionError):
                            remaining = graph.get_state(graph_config).next
                            if not remaining and board.outcome:
                                self.store.finish(run_id, board.outcome)
                                return self.store.run(run_id)
                            if not remaining:
                                self.store.finish(run_id, "failed", "图执行步数已达上限。")
                                raise
                            stop = DeliberationPause(kind="graph_steps")
                            reason = "本次图执行步数已达上限，可从检查点继续。"
                        else:
                            stop, reason = exc.pause, str(exc)
                        board.outcome, board.stop_reason = "partial", reason
                        if not board.deliberation:
                            board.budget_pause = stop
                        if board.deliberation:
                            pending = unfinished_ids(board)
                            if board.deliberation.convergence:
                                pending.extend(board.deliberation.convergence.pending_ids)
                            if board.decisions:
                                latest = board.decisions[-1]
                                if latest.kind == "proposal_confirm" and latest.value.get("approve") is False:
                                    pending.append(latest.id)
                            board.deliberation.pause = stop
                            board.deliberation.convergence = result(
                                "BUDGET_EXHAUSTED", reason, pending=pending,
                            )
                        try:
                            self.store.publish(run_id, current, "budget", board, finish_partial=True)
                        except Cancelled:
                            self.store.finish(run_id, "cancelled")
                    except Cancelled:
                        self.store.finish(run_id, "cancelled")
                    except ModelError as exc:
                        self.store.finish(run_id, "failed", str(exc))
                    except Exception:
                        self.store.finish(run_id, "failed", "流程执行异常，已保留已提交版本。")
                        raise
            finally:
                runner.close()
            return self.store.run(run_id)
