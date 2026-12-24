from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import replace
from threading import Lock
from typing import TypeVar
from urllib.parse import urlsplit

import httpx
from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, OpenAI
from pydantic import BaseModel, ValidationError

from integration import prompts
from integration.budgets import TASK_PHASE
from integration.context_budget import ContextBudgetExceeded as ContextBudgetExceeded
from integration.context_budget import ModelError as ModelError
from integration.context_budget import (
    compact_board_context,
    compact_design_input,
    compact_plan_repair,
    estimate_tokens,
    prepare_input,
    project_report_context,
)
from integration.mock import mock_reply
from integration.model_routes import group_for, resolve_model
from integration.presentation import STAGES
from integration.schemas import ROLE_NAMES, RunConfig, canonical, digest
from integration.secret_guard import guard_request, redact_secrets
from integration.storage import Store

T = TypeVar("T", bound=BaseModel)


class IncompleteStream(ModelError):
    pass


def read_spec_stream(stream, store, run_id, started, timeout, call_id):
    parts = []
    size = 0
    finish = usage = None
    last = started - 10
    try:
        for chunk in stream:
            now = time.monotonic()
            if now - started >= timeout:
                raise TimeoutError
            if chunk.usage is not None:
                usage = chunk.usage.model_dump(mode="json")
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            finish = choice.finish_reason or finish
            # Never persist intermediate reasoning or unvalidated JSON.
            if choice.delta and choice.delta.content:
                parts.append(choice.delta.content)
                size += len(parts[-1])
            if now - last >= 10:
                store.check_cancel(run_id)
                store.activity(run_id, f"已接收需求正文 {size} 字" if size else "模型正在准备需求正文",
                               kind="spec_progress", subject=str(call_id))
                last = now
    finally:
        stream.close()
    if finish not in {"stop", "length"}:
        raise IncompleteStream("需求响应未正常结束，已停止，未保存不完整的规格。")
    return "".join(parts), usage, finish == "length"


class BuildModelTimeout(ModelError):
    pass


class ModelInvalidOutput(ModelError):
    pass


def repeated_truncation(diagnostics: list[str | None]) -> bool:
    # A malformed JSON tail on the last retry must not mask two length stops.
    return sum(item in {"模型输出被截断", "模型返回空响应或内容被截断"} for item in diagnostics[-3:]) >= 2


class ModelOutputTruncated(ModelInvalidOutput):
    pass


def prompt_schema(value):
    """Remove display annotations, preserving fields named title and all validation keywords."""
    if isinstance(value, list):
        return [prompt_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {key: prompt_schema(item) for key, item in value.items()
            if not (key == "title" and isinstance(item, str))}


def estimate_input_tokens(system: str, content: str, *, provider: str) -> int:
    joined = system + content
    byte_count = len(joined.encode())
    if provider == "api":
        return byte_count + 128
    ascii_count = len(joined.encode("ascii", errors="ignore"))
    wide_bytes = byte_count - ascii_count
    # Reserve headroom for JSON punctuation, mixed scripts and message framing.
    return (2 * ascii_count + 2) // 3 + (3 * wide_bytes + 3) // 4 + 256


def configured_model() -> RunConfig:
    endpoint = os.environ.get("MODEL_BASE_URL", "").strip().rstrip("/")
    key = os.environ.get("MODEL_API_KEY", "").strip()
    name = os.environ.get("MODEL_NAME", "").strip()
    if endpoint or key or name:
        parsed = urlsplit(endpoint)
        if (
            not key
            or not name
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("请完整配置通用模型的接口地址、模型名和密钥。")
        return RunConfig(mode="api", base_url=endpoint, model=name, technical_mode=True)
    if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
        raise ValueError("请先在项目的配置文件中填写深度求索接口密钥。")
    return RunConfig(
        mode="deepseek",
        model=os.environ.get("DEEPSEEK_MODEL", "").strip() or "deepseek-flash",
        technical_mode=True,
    )


def validation_detail(exc: ValueError) -> str:
    if not isinstance(exc, ValidationError):
        return str(exc)
    descriptions = {
        "missing": "缺少必填字段",
        "literal_error": "取值不在允许范围内",
        "extra_forbidden": "包含未定义字段",
        "json_invalid": "不是有效的结构化数据",
        "too_long": "条目数量超限",
        "too_short": "条目数量不足",
        "string_too_short": "文本为空",
        "string_too_long": "文本长度超限",
        "string_type": "应为文本",
        "list_type": "应为 JSON 数组，不能是对象、单个字符串或 null",
        "dict_type": "应为 JSON 对象",
        "model_type": "应为包含所需字段的 JSON 对象",
    }
    errors = exc.errors(include_input=False, include_url=False)
    return "；".join(
        f"{'.'.join(map(str, error['loc'])) or '整体输出'}："
        + (str(error.get("ctx", {}).get("error", "校验不通过"))[:800]
           if error["type"] == "value_error"
           else descriptions.get(error["type"], "格式或类型不符合要求"))
        + (
            f"（允许值：{error['ctx']['expected']}）"
            if error["type"] == "literal_error" and error.get("ctx", {}).get("expected")
            else f"（最多 {error['ctx']['max_length']} 字符）"
            if error["type"] == "string_too_long"
            else f"（最多 {error['ctx']['max_length']} 条）"
            if error["type"] == "too_long" and "max_length" in error.get("ctx", {})
            else f"（至少 {error['ctx']['min_length']} 条）"
            if error["type"] == "too_short" and "min_length" in error.get("ctx", {})
            else ""
        )
        for error in errors[:3]
    )


def _call_subject(phase: str, payload: dict) -> str:
    # Extract identifiers before prompt compaction, without changing cache keys.
    for key, field in (("当前文件", "path"), ("任务", "id"), ("option", "id"),
                       ("proposal", "option_id"), ("issue", "option_id")):
        item = payload.get(key)
        if isinstance(item, dict) and item.get(field):
            return str(item[field])
    return str(payload.get("option_id") or payload.get("task_id") or phase)


class ModelRunner:
    def __init__(self, store: Store, run_id: str, config: RunConfig, *, resuming: bool = False):
        self.store, self.run_id, self.config = store, run_id, config
        self.resuming = resuming
        self.restored = set()
        self.funnel_context: dict = {}
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        base_url = "https://api.deepseek.com"
        if config.mode == "api":
            current = configured_model()
            if current.mode != "api" or current.base_url != config.base_url:
                raise ValueError("该任务使用的接口地址与当前配置不同，请恢复原配置或新建任务。")
            base_url = current.base_url
            key = os.environ.get("MODEL_API_KEY", "").strip()
        if config.mode == "deepseek" and not key:
            raise ValueError("请先在项目配置文件中填写深度求索的接口密钥。")
        self.routes = {g: resolve_model(config, g) for g in ("DRAFT", "REVIEW", "CODE")}
        self.default_provider = (base_url, key)
        self.client_lock = Lock()
        self.clients = {}
        self.client = (
            OpenAI(api_key=key, base_url=base_url, max_retries=0) if config.mode != "mock" else None
        )

    def client_for(self, route):
        if self.config.mode == "mock" or (route.endpoint, route.key) == self.default_provider:
            return self.client
        with self.client_lock:
            if route not in self.clients:
                self.clients[route] = OpenAI(api_key=route.key, base_url=route.endpoint, max_retries=0)
            return self.clients[route]

    def close(self) -> None:
        for client in self.clients.values():
            client.close()
        if self.client:
            self.client.close()

    def run(
        self,
        phase: str,
        role: str,
        payload: dict,
        schema: type[T],
        validate: Callable[[T], None] | None = None,
        *, subject: str | None = None, span_id: str | None = None,
    ) -> T:
        subject = subject or _call_subject(phase, payload)
        route = self.routes[group_for(phase, role)]
        task_label = f"{ROLE_NAMES[role]}在{STAGES[phase]}阶段"
        local = phase == "scope_repair"
        if self.funnel_context and not local:
            payload = {**payload, "funnel": self.funnel_context}
        input_hash = digest(payload)
        if phase in {"respond", "review_revision", "revise_option_design", "score", "score_feedback",
                     "revise_feedback_option", "signoff", "critique"}:
            payload = compact_board_context(payload)
        file_stage = phase == "project_file"
        base = prompts.COMMON.rstrip("，") + "。" if file_stage else prompts.BASE
        system = f"{base}\n{prompts.ROLES[role]}\n{prompts.TASKS[phase]}"
        if self.config.uses_practical_review and phase not in {
            "task_execute", "task_review", "project_probe", "project_plan", "project_file",
            "project_review", "project_runtime_repair", "project_patch", "project_html_tail", "project_test_outline", "project_test_case",
        }:
            system += "\n" + prompts.PRACTICAL_REVIEW
        if self.config.uses_funnel and not local:
            system += ("\n若提供 funnel，仅处理 active_candidates 内的方向，遵守用户偏好、排除项及已冻结范围。"
                       "禁止把延期或排除功能纳入首版，禁止新增产品方向或扩大范围。")
        if phase == "engineering_design" and payload.get("分段设计"):
            system += ("\n按分段设计和下方 JSON Schema 输出本段字段。"
                       "已确认需求由程序合并，无需复述。契约优先写可执行规则，避免重复论述。")
        contract = schema.model_json_schema()
        if self.config.workflow_mode == "full" and not phase.startswith("project_"):
            contract = prompt_schema(contract) | {"title": contract.get("title", schema.__name__)}
        system += "\nJSON Schema: " + canonical(contract)
        prompt_hash = digest(system)
        task_prefix = f"{phase}:{role}:{input_hash[:20]}:"
        if local:
            task_prefix = f"{phase}:{role}:{payload['scope_hash']}:{input_hash}:"
        if self.config.mode != "mock":
            task_prefix += digest([route.name, route.endpoint])[:16] + ":"
        task = task_prefix + prompt_hash[:12]
        # Existing task_results is transactionally populated only after all validators pass.
        # Keep legacy prefixes readable by previous checkpoints and diagnostic tools.
        if phase in {"diverge", "score", "score_feedback", "signoff"}:
            stage = TASK_PHASE.get(phase, phase)
            task = f"{phase}:{role}:{input_hash}:{prompt_hash}:{stage}:{self.config.model if self.config.mode == 'mock' else route.name}"
            if self.config.mode != "mock":
                task += ":" + digest(route.endpoint)[:16]
        spec_limit = self.config.requirements_output_limit if phase == "requirements_spec" else None
        if spec_limit and spec_limit != self.config.max_output_tokens:
            task += f":limit-{spec_limit}"
        manual = bool(self.config.recovery_id and task == self.config.recovery_task and not local)
        if manual:
            task += ":manual-" + self.config.recovery_id
            if self.config.recovery_model:
                route = replace(route, name=self.config.recovery_model)
            if self.config.recovery_note:
                payload = {**payload, "人工修复建议（遵守已确认范围和输出格式）": self.config.recovery_note}
                input_hash = digest(payload)
        report_stage = phase.startswith("report_")
        repairable_stage = report_stage or file_stage or phase in {
            "project_plan", "project_probe", "project_review", "project_runtime_repair", "project_patch", "project_html_tail", "project_test_outline", "project_test_case",
            "requirements_spec", "engineering_design",
            "task_decompose", "plan_review", "plan_repair", "task_execute", "task_review", "internal_resolution",
            "critique", "critique_assumption", "score", "synthesize", "feasibility_gate",
            "respond", "review_revision", "requirement_trace",
            "problem_explore", "problem_definition", "semantic_cluster", "supplement_divergence",
            "scope_refine", "diverge", "score_feedback", "feedback_impact",
            "revise_feedback_option", "revise_feedback_wording",
            "revise_option_design", "hard_block_review", "signoff",
        }
        cached = self.store.cached(self.run_id, task)
        if cached is not None:
            try:
                result = schema.model_validate_json(cached)
                if validate:
                    validate(result)
            except ValueError:
                self.store.invalidate_cached(self.run_id, task, cached)
            else:
                if self.resuming and task not in self.restored:
                    self.store.record_cached(self.run_id, task, role, input_hash, prompt_hash,
                                             subject=subject, span_id=span_id)
                    self.restored.add(task)
                self.store.activity(self.run_id, f"复用 {phase} 结果", kind="cache_hit", subject=subject)
                return result
        if not manual and (file_stage or (
            self.resuming and not self.config.uses_funnel and (report_stage or phase == "critique")
        )):
            for saved_task, saved in self.store.cached_phase(self.run_id, phase):
                if saved_task.startswith(task_prefix):
                    try:
                        result = schema.model_validate_json(saved)
                        if validate:
                            validate(result)
                    except ValueError:
                        continue
                    self.store.activity(self.run_id, f"恢复 {phase} 结果", kind="cache_hit", subject=subject)
                    return result

        previous = [row for row in self.store.call_log(self.run_id) if row["task"] == task]
        diagnostics = [row["diagnostic"] for row in previous]
        if file_stage and repeated_truncation(diagnostics):
            raise ModelOutputTruncated(f"{task_label}的输出被截断。")
        first_attempt = 0 if repairable_stage and self.resuming else len(previous)
        attempt_limit = 3
        if self.config.uses_funnel:
            # A process restart cannot buy three more attempts on identical invalid output.
            first_attempt = sum(row["status"] == "invalid_output" for row in previous)
        if self.resuming and phase == "score" and first_attempt == attempt_limit:
            # One explicit recovery attempt after the failed batch, never a fresh retry loop.
            attempt_limit += 1
        if local:
            prefix = f"{phase}:{role}:{payload['scope_hash']}:"
            spent = sum(r["task"].startswith(prefix) for r in self.store.call_log(self.run_id))
            if previous or spent >= self.config.max_scope_repairs:
                raise ModelInvalidOutput("范围修复次数已用尽或相同请求已失败")
            attempt_limit = 1
        if phase == "signoff" and self.config.uses_practical_review:
            # Reopening the same snapshot must not repeat corrections already tried.
            first_attempt = sum(row["status"] == "invalid_output" for row in previous)
            attempt_limit = 2
        last_diagnostic = previous[-1]["diagnostic"] if previous and repairable_stage else None
        repair = (
            f"\n上次校验问题：{last_diagnostic}。请按要求重新返回完整的 JSON。"
            if last_diagnostic
            else ""
        )
        if manual:
            # A deliberate retry has its own bounded batch, even across process restarts.
            first_attempt = len(previous)
            attempt_limit = min(attempt_limit, 3)
        output_limit = self.config.recovery_limit if manual else spec_limit or self.config.max_output_tokens
        if local:
            output_limit = min(output_limit, 2048)
        if phase == "plan_review":
            output_limit = min(output_limit, 2048)
        if phase == "project_patch":
            output_limit = min(output_limit, 3072)
        if phase == "project_test_outline":
            output_limit = min(output_limit, 4096)
        elif phase == "project_test_case":
            output_limit = min(output_limit, 2048)
        if phase == "review_revision" and self.config.workflow_mode == "full" and self.config.deliberation_mode == "complete":
            output_limit = min(output_limit, 3072, 1024 + 512 * len(payload.get("required_issue_ids", ())))
        if first_attempt >= attempt_limit and phase == "signoff" and last_diagnostic:
            raise ModelInvalidOutput(f"{task_label}已停止重复校验：{last_diagnostic}")
        for attempt in range(first_attempt, attempt_limit):
            limit = self.config.max_context_tokens
            # Keep diagnostics in the ledger, but do not echo an unbounded exception back to the model.
            hint = repair if len(repair) <= 1600 else repair[:1200] + "…（中间已省略）…" + repair[-320:]
            request_payload = payload
            if phase in {"requirements_spec", "engineering_design", "project_probe", "project_plan", "project_review",
                         "project_file", "project_patch", "plan_repair", "plan_review"}:
                request_payload = project_report_context(payload, limit)
                if phase == "engineering_design":
                    request_payload = compact_design_input(system, request_payload, hint, limit)
                if attempt == first_attempt and estimate_tokens(request_payload) < estimate_tokens(payload):
                    self.store.activity(self.run_id, f"整理上下文：估算 {estimate_tokens(payload)} → "
                                        f"{estimate_tokens(request_payload)} Token，完整原件保留。", kind="context")
            if phase in {"plan_repair", "plan_review"}:
                # Repeated reviews need the entire plan, not the entire upstream discussion.
                available = min(limit - estimate_tokens(system + hint) - 1,
                                12500 if phase == "plan_review" else 24000)
                if estimate_tokens(request_payload) > available:
                    request_payload = compact_plan_repair(request_payload, available)
            outgoing, content = prepare_input(system, request_payload, hint, limit)
            provider = self.config.mode if route.deepseek or self.config.mode == "mock" else "api"
            request_estimate = estimate_input_tokens(system, content, provider=provider) + output_limit
            if local and request_estimate > self.config.scope_patch_tokens:
                raise ModelInvalidOutput("局部补丁超过单次预算")
            try:
                guard_request(system, content, route.name)
            except ValueError as exc:
                raise ModelError(str(exc)) from None
            client = self.client_for(route)
            call_id, timeout = self.store.reserve(
                self.run_id,
                task,
                role,
                input_hash,
                prompt_hash,
                request_estimate,
                self.config, model=route.name, subject=subject, span_id=span_id,
            )
            started = time.monotonic()
            usage = None
            truncated = False
            try:
                if client is None:
                    raw = canonical(mock_reply(phase, role, outgoing))
                    total = max(1, (len(system) + len(content) + len(raw)) // 3)
                    usage = {
                        "total_tokens": total,
                        "prompt_tokens": (len(system) + len(content)) // 3,
                        "completion_tokens": total - (len(system) + len(content)) // 3,
                        "simulated": True,
                    }
                else:
                    streaming = phase == "requirements_spec" and (
                        self.config.recovery_stream if manual else route.name.lower().startswith("qwen")
                    )
                    completion = client.chat.completions.create(
                        **({"stream": True, "stream_options": {"include_usage": True}} if streaming else {}),
                        model=route.name,
                        messages=[
                            {"role": "system", "content": system},
                            {"role": "user", "content": content},
                        ],
                        response_format={"type": "json_object"},
                        max_tokens=output_limit,
                        **(
                            {"extra_body": {"thinking": {"type": "disabled"}}}
                            if route.deepseek
                            else {}
                        ),
                        timeout=timeout,
                    )
                    if streaming:
                        raw, usage, truncated = read_spec_stream(
                            completion, self.store, self.run_id, started, timeout, call_id
                        )
                    else:
                        usage = completion.usage.model_dump(mode="json") if completion.usage else None
                        raw = completion.choices[0].message.content if completion.choices else None
                        truncated = bool(completion.choices and completion.choices[0].finish_reason == "length")
                    if truncated:
                        raise ValueError("模型输出被截断")
                    if not raw:
                        raise ValueError("模型返回空响应")
                try:
                    raw = redact_secrets(raw)
                    result = schema.model_validate_json(raw)
                except ValidationError as exc:
                    errors = exc.errors(include_input=False, include_url=False)
                    if phase == "respond" and all(error["loc"][:1] == ("revision",) for error in errors):
                        response = json.loads(raw)
                        response["revision"] = None
                        result = schema.model_validate(response)
                    elif self.config.uses_funnel and phase == "diverge":
                        response = json.loads(raw)
                        if not isinstance(response, dict) or not isinstance(response.get("options"), list):
                            raise
                        for option in response["options"]:
                            if not isinstance(option, dict):
                                raise
                            summary = option.pop("approach_summary", None)
                            if summary and not option.get("approach"):
                                option["approach"] = summary
                            if isinstance(option.get("implementation_path"), str):
                                option["implementation_path"] = [option["implementation_path"]]
                            option.pop("assumptions_note", None)
                            assumptions = option.get("assumptions")
                            if isinstance(assumptions, list):
                                for assumption in assumptions:
                                    if isinstance(assumption, dict):
                                        assumption.pop("verification_plan_note", None)
                        result = schema.model_validate(response)
                    elif allowed_generated_annotations(phase, errors):
                        result = schema.model_validate_json(raw, extra="ignore")
                    else:
                        raise
                if validate:
                    validate(result)
            except (httpx.TransportError, TimeoutError, IncompleteStream) as exc:
                label = "请求超时" if isinstance(exc, (httpx.TimeoutException, TimeoutError)) else "响应中断"
                self.store.end_call(call_id, "unknown", usage, time.monotonic() - started, diagnostic=label)
                raise ModelError(f"{task_label}{label}，未收到完整结果，已停止自动重试。") from None
            except (APIConnectionError, APIStatusError) as exc:
                status = getattr(exc, "status_code", None)
                rejected = status is not None and 400 <= status < 500 and status not in {408, 499}
                label = f"状态码 {status}" if status else (
                    "请求超时" if isinstance(exc, APITimeoutError) else "连接错误"
                )
                self.store.end_call(
                    call_id, "rejected" if rejected else "unknown",
                    {"total_tokens": 0} if rejected else usage,
                    time.monotonic() - started, diagnostic=label,
                )
                if phase == "requirements_spec" and (
                    isinstance(exc, APITimeoutError) or status in {408, 504}
                    or (status is None and time.monotonic() - started >= 30)
                ):
                    raise ModelError(f"{task_label}未收到完整结果（{label}），已停止自动重试。") from None
                # A long construction request already spent its full network timeout.
                # Let the user resume from the saved file instead of silently waiting again.
                if phase.startswith("project_") and (isinstance(exc, APITimeoutError) or status == 408):
                    raise BuildModelTimeout(f"{task_label}调用模型超时，已保存此前的构建进度。") from None
                if status == 402 or (status in {400, 403, 429} and any(
                    term in str(exc).lower() for term in ("insufficient_quota", "insufficient balance",
                    "insufficient_balance", "quota exceeded", "arrearage", "余额不足", "额度耗尽")
                )):
                    raise ModelError(f"{task_label}模型额度或余额不足，请核对额度后手动继续。") from None
                if attempt + 1 < attempt_limit and (status is None or status in {408, 429} or status >= 500):
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise ModelError(f"{task_label}调用模型失败（{label}）。") from None
            except APIError:
                self.store.end_call(call_id, "unknown", usage, time.monotonic() - started, diagnostic="响应异常")
                raise ModelError(f"{task_label}接口响应异常，请检查模型和接口设置。") from None
            except ValueError as exc:
                detail = redact_secrets(validation_detail(exc))
                self.store.end_call(
                    call_id,
                    "invalid_output",
                    usage,
                    time.monotonic() - started,
                    diagnostic=detail,
                )
                diagnostics.append(detail)
                if truncated and phase == "requirements_spec" and attempt + 1 < attempt_limit:
                    # Automatic escalation only within an explicitly selected ceiling.
                    ceiling = 32768 if manual and self.config.recovery_expand else output_limit
                    if output_limit < ceiling:
                        output_limit = min(ceiling, output_limit * 2)
                        self.store.activity(self.run_id, f"截断后调整单次上限为 {output_limit}", kind="budget")
                    repair = "上次 JSON 被截断。请压缩描述、去除重复内容，保留所有必填字段、需求与验收标准，返回完整 JSON。"
                    continue
                if (repairable_stage or not repair) and attempt + 1 < attempt_limit:
                    repair = f"\n上次校验问题：{detail}。请按要求重新返回完整的 JSON。"
                    if file_stage:
                        repair += ' 将完整文件文本放在 {"content":"..."} 中，勿用说明代替源码。'
                        if "unterminated string literal" in detail:
                            repair += (
                                " 请重写该处字面量并检查上下文。多行字符串使用三引号。"
                                " 涉及反斜线时可用 chr(92) 或为 SQL ESCAPE 选择一个普通字符，"
                                " 并同步对该字符及通配符进行转义。"
                            )
                    continue
                if truncated or (file_stage and repeated_truncation(diagnostics)):
                    raise ModelOutputTruncated(f"{task_label}的输出被截断。") from None
                raise ModelInvalidOutput(f"{task_label}的输出未通过校验：{detail}") from None
            except BaseException:
                self.store.end_call(call_id, "unknown", usage, time.monotonic() - started)
                raise
            self.restored.add(task)
            self.store.complete_call(call_id, result.model_dump_json(), usage, time.monotonic() - started)
            self.store.check_cancel(self.run_id)
            return result
        raise ModelError(f"{task_label}已达到请求次数上限。请在失败恢复区确认后重新尝试。")


def allowed_generated_annotations(phase: str, errors: list[dict]) -> bool:
    if any(error["type"] != "extra_forbidden" for error in errors):
        return False
    if phase == "score":
        return True
    if phase not in {"synthesize", "supplement_divergence", "revise_option_design", "revise_feedback_option"}:
        return False
    program_fields = {
        "id", "version", "status", "claim_ids", "change_reason", "hard_constraint_results",
        "elimination_reason", "parent_option_ids", "parent_versions", "inherited_limitations",
        "features_note", "features_note_removed", "limitations_note",
    }
    annotations = {("fusions_note",), ("note",), ("relations",)} if phase in {
        "synthesize", "supplement_divergence",
    } else set()
    if phase == "supplement_divergence":
        annotations.add(("round",))
    return all(
        ("option" in error["loc"] and error["loc"][-1] in program_fields)
        or error["loc"] in annotations
        for error in errors
    )
