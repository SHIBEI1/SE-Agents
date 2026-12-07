"""Local handlers for the bookstore demonstration."""

import ast
import hashlib
import json
from pathlib import Path

from .plan import PlanError

TEMPLATES = Path(__file__).resolve().parent / "templates"

BOOKSTORE_OUTPUTS = {
    "T-001": ("src/bookstore/models.py", "src/bookstore/storage.py"),
    "T-002": ("src/bookstore/catalog.py",),
    "T-003": ("src/bookstore/cart.py",),
    "T-004": ("src/bookstore/orders.py",),
    "T-005": ("src/bookstore/admin.py",),
}


def execute(engine, task, root: Path) -> Path:
    task_id = task["id"]
    outputs = BOOKSTORE_OUTPUTS.get(task_id)
    if outputs is None or task["type"] != "code" or tuple(task["outputs"]) != outputs:
        raise PlanError("此任务尚未注册本地执行器")

    engine.start(task_id)
    attempt = engine.records[task_id].attempts
    target = root / task_id / f"attempt-{attempt}"
    try:
        target.mkdir(parents=True, exist_ok=False)
        hashes = {}
        for relative in outputs:
            source = (TEMPLATES / Path(relative).name).read_text(encoding="utf-8-sig")
            ast.parse(source, filename=relative)
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(source, encoding="utf-8")
            hashes[relative] = hashlib.sha256(destination.read_bytes()).hexdigest()
        evidence = target / "evidence.json"
        evidence.write_text(
            json.dumps(
                {
                    "task": task_id,
                    "attempt": attempt,
                    "files": list(outputs),
                    "sha256": hashes,
                    "checks": ["Python syntax parsed for all generated files"],
                    "executor": "local-template",
                    "behavior_verified": False,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except (OSError, SyntaxError, UnicodeError) as exc:
        engine.fail(task_id, str(exc))
        raise PlanError(f"执行失败：{exc}") from exc
    engine.submit_result(task_id, str(evidence))
    return evidence
