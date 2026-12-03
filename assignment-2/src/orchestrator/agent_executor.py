"""Generate task files using a configured model and preserve execution evidence."""
import ast
import hashlib
import json
from pathlib import Path, PurePosixPath

from .agent import request_json
from .plan import PlanError


def execute_agent(engine, task, root):
    if task["type"] == "human":
        raise PlanError("人工任务需登记人工结果")
    engine.start(task["id"])
    record = engine.records[task["id"]]
    target = root / task["id"] / f"attempt-{record.attempts}"
    try:
        target.mkdir(parents=True, exist_ok=False)
        context = {}
        for dependency in task["depends_on"]:
            previous = engine.records[dependency]
            evidence_path = Path(previous.result)
            evidence = json.loads(evidence_path.read_text(encoding="utf-8-sig"))
            for relative in evidence["files"]:
                source = (evidence_path.parent / relative).resolve()
                if not source.is_relative_to(evidence_path.parent.resolve()):
                    raise PlanError("依赖产物路径越界")
                context[relative] = source.read_text(encoding="utf-8-sig")
        response = request_json(
            "Implement this task. Return a JSON object with files mapping relative path to complete "
            "UTF-8 source text. Generate exactly the declared outputs. Use the dependency files as "
            'the interface contract. For Python use the standard library; HTML/CSS/JS follow the specification. Schema: {"files": {"relative/path": "full text"}}. Do not return an array or markdown fences.\n'
            + json.dumps({"specification": engine.specification, "task": task, "dependencies": context}, ensure_ascii=False)
        )
        (target / "model-response.json").write_text(
            json.dumps(response, ensure_ascii=False, indent=2), encoding="utf-8")
        files = response.get("files")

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
            if relative.endswith(".py"):
                ast.parse(content, filename=relative)

        hashes = {}
        for relative, content in files.items():
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(content, encoding="utf-8")
            hashes[relative] = hashlib.sha256(destination.read_bytes()).hexdigest()
        evidence = target / "evidence.json"
        evidence.write_text(json.dumps({
            "task": task["id"], "attempt": record.attempts,
            "files": list(files), "sha256": hashes, "checks": ["syntax: " + name for name in files if name.endswith(".py")],
            "executor": "deepseek", "behavior_verified": False,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        detail = str(exc) if isinstance(exc, PlanError) else type(exc).__name__
        engine.fail(task["id"], detail)
        raise PlanError(f"Agent 执行失败：{detail}") from exc
    engine.submit_result(task["id"], str(evidence))
    return evidence




