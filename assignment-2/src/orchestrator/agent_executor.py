"""Generate task files using a configured model and preserve execution evidence."""
import hashlib
import json
from functools import partial
from pathlib import Path, PurePosixPath

from integration.secret_guard import redact_secrets

from .agent import ModelRequestError
from .agent import request_json as model_request
from .engine import TaskStatus
from .plan import PlanError
from .source_checks import apply_patches, validate_syntax

request_json = partial(model_request, group="CODE")


def execute_agent(engine, task, root):
    if task["type"] == "human":
        raise PlanError("人工任务需登记人工结果")
    if not str(getattr(engine, "specification", "")).strip():
        raise PlanError(
            "计划缺少完整 specification；请重新 decompose 或为旧计划补充规格后再执行"
        )
    previous_result = engine.records[task["id"]].result
    engine.start(task["id"])
    record = engine.records[task["id"]]
    target = root / task["id"] / f"attempt-{record.attempts}"
    try:
        target.mkdir(parents=True, exist_ok=False)
        context = {}
        for previous in engine.artifact_prerequisites(task["id"]):
            evidence_path = Path(previous.result or "")
            evidence = json.loads(evidence_path.read_text(encoding="utf-8-sig"))
            for relative in evidence["files"]:
                source = (evidence_path.parent / relative).resolve()
                if not source.is_relative_to(evidence_path.parent.resolve()):
                    raise PlanError("依赖产物路径越界")
                context[relative] = source.read_text(encoding="utf-8-sig")
        prior = target.parent / f"attempt-{record.attempts - 1}"
        previous_files = {}
        if record.attempts > 1 and (prior / "evidence.json").is_file():
            engine._verify_evidence(task, str(prior / "evidence.json"))
            previous_files = {p: (prior / p).read_text(encoding="utf8") for p in task["outputs"]}
        payload = {
            "previous_files": previous_files,
            "specification": engine.specification,
            "task": task,
            "output_owners": {path: item["id"] for item in engine.plan["tasks"]
                              for path in item["outputs"]},
            "dependencies": context,
            "上次失败或退回原因": previous_result,
        }
        if engine.plan.get("change_request"):
            payload["approved_change_request"] = engine.plan["change_request"]
        response, raw = request_json(
            "Never add a package.json unless listed in task.outputs. Use node builtins for mjs tests. Use concise table-driven tests. Escape all JSON strings correctly. Implement ONLY task.outputs. output_owners lists the whole project for coordination. "
            "Files owned by other tasks will be created separately. Reference their exact paths "
            "and agree on interfaces, but never generate or duplicate them. Keep browser scripts "
            "compatible with the HTML loading mode and with each other. "
            "Implement this task. Return a JSON object with files mapping relative path to complete "
            "UTF-8 source text. Generate exactly the declared outputs. Use the dependency files as "
            "the interface contract. For Python use the standard library; HTML/CSS/JS follow the specification. "
            "If a previous failure or rejection reason is provided, fix that cause instead of repeating it. "
            'Schema: {"files": {"relative/path": "full text"}}. Do not return an array or markdown fences. '
            'When previous_files exists you may instead return {"patches":[{"path":"...",'
            '"find":"unique text","replace":"..."}]}.\n'
            + json.dumps(payload, ensure_ascii=False),
            capture=True,
        )
        (target / "model-response.json").write_text(
            redact_secrets(json.dumps(response, ensure_ascii=False, indent=2)), encoding="utf-8"
        )
        files = response.get("files") if isinstance(response, dict) else None
        if isinstance(response, dict) and "patches" in response:
            if "files" in response:
                raise PlanError("不能同时提交 files 和 patches")
            files = apply_patches(previous_files, response["patches"])
        if not isinstance(files, dict):
            raise PlanError("模型 files 字段必须是路径到文件内容的对象")
        if set(files) != set(task["outputs"]):
            missing = sorted(set(task["outputs"]) - set(files))
            extra = sorted(set(files) - set(task["outputs"]))
            raise PlanError(f"产物不匹配，缺少 {missing}，额外 {extra}")
        for relative, content in files.items():
            path = PurePosixPath(relative)
            if path.is_absolute() or ".." in path.parts or "\\" in relative or ":" in relative:
                raise PlanError("模型产物路径非法")
            if not isinstance(content, str):
                raise PlanError("模型产物必须是文本")
            validate_syntax(relative, content)

        hashes = {}
        for relative, content in files.items():
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(content, encoding="utf-8")
            hashes[relative] = hashlib.sha256(destination.read_bytes()).hexdigest()
        evidence = target / "evidence.json"
        evidence.write_text(
            json.dumps(
                {
                    "task": task["id"],
                    "attempt": record.attempts,
                    "files": list(files),
                    "sha256": hashes,
                    "checks": [
                        "syntax: " + name for name in files if name.endswith(".py")
                    ],
                    "executor": "deepseek",
                    "behavior_verified": False,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except ModelRequestError as exc:
        _write_error(target, exc.raw, str(exc))
        _fail_if_running(engine, task["id"], f"模型请求失败：{exc}")
        raise PlanError(f"Agent 执行失败：{exc}") from exc
    except PlanError as exc:
        _write_error(target, None, str(exc))
        _fail_if_running(engine, task["id"], str(exc))
        raise
    except Exception as exc:
        _write_error(target, None, f"{type(exc).__name__}: {exc}")
        _fail_if_running(engine, task["id"], f"{type(exc).__name__}: {exc}")
        raise PlanError(f"Agent 执行失败：{type(exc).__name__}") from exc
    engine.submit_result(task["id"], str(evidence))
    return evidence


def _write_error(target: Path, raw: str | None, message: str) -> None:
    try:
        target.mkdir(parents=True, exist_ok=True)
        (target / "error.json").write_text(
            json.dumps({"error": redact_secrets(message), "raw_saved": raw is not None}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if raw is not None:
            (target / "model-response.raw.txt").write_text(redact_secrets(raw), encoding="utf-8")
    except OSError:
        pass


def _fail_if_running(engine, task_id: str, reason: str) -> None:
    try:
        if engine.records[task_id].status.value == "running":
            engine.fail(task_id, redact_secrets(reason))
    except Exception:
        pass



def run_trial(engine, plan, root):
    """Continue one trial from its verified checkpoints, without signing off tasks."""
    if plan != engine.plan:
        raise PlanError("试跑计划与当前状态库不匹配")
    engine.verify_trial_checkpoint()
    tasks = {task["id"]: task for task in plan["tasks"] if task["type"] != "human"}
    for key, record in engine.records.items():
        if key in tasks and record.status == TaskStatus.AWAITING_ACCEPTANCE:
            engine.verify_trial_artifact(key)
        elif key in tasks and record.status == TaskStatus.FAILED:
            engine.retry(key)

    while ready := [key for key in engine.ready_tasks() if key in tasks]:
        task_id = ready[0]
        try:
            execute_agent(engine, tasks[task_id], root)
            engine.verify_trial_artifact(task_id)
        except PlanError as exc:
            raise PlanError(f"{task_id}：{exc}") from exc
    return engine.records

def generate_trial(engine, plan, root):
    """Retry invalid generated outputs, never bypass checkpoint validation."""
    retries = {}
    while True:
        try:
            return run_trial(engine, plan, root)
        except PlanError as exc:
            failed = [k for k, r in engine.records.items() if r.status == TaskStatus.FAILED]
            if len(failed) != 1 or not str(exc).startswith(failed[0] + "："):
                raise
            key = failed[0]
            if retries.get(key, 0) >= 2 or "HTTP 40" in str(exc):
                raise
            retries[key] = retries.get(key, 0) + 1
