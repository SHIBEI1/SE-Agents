"""Replay a complete mock run with and without a versioned objection history."""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in (".", "assignment-1", "assignment-2/src", "assignment-3", "tests")]

from test_human_funnel import _auto_answer  # noqa: E402

from integration import models  # noqa: E402
from integration.context_budget import estimate_tokens  # noqa: E402
from integration.schemas import RunConfig  # noqa: E402
from integration.service import Service  # noqa: E402


def history(option, count):
    # Synthetic closed issues from an archived candidate, added at the score request boundary.
    return [dict(id=f"OLD-{index}", status="resolved", kind="technical",
                 option_id=option["id"], option_version=option["version"], severity="minor",
                 author="tech", reason=f"第 {index} 项边界条件的回归结果需要独立核查。",
                 action="按修改前后的输入和响应核对边界值，并检查失败路径。",
                 latest_transition=dict(actor="devil", to_status="resolved",
                                        rationale="独立复核已覆盖正常、异常及恢复路径。"))
            for index in range(count)]


def run_case(count, enabled):
    total = 0
    original = models.ModelRunner.run
    encode = models.prepare_input
    compact = models.compact_board_context


    def run(self, phase, role, payload, *args, **kwargs):
        if phase == "score" and count:
            old = history({"id": "OPT-ARCHIVED", "version": 1}, count)
            payload = dict(payload, objections=payload["objections"] + old)
        return original(self, phase, role, payload, *args, **kwargs)

    def project(payload):
        return compact(payload) if enabled else payload

    def prepare(system, payload, repair, limit):
        nonlocal total
        outgoing, text = encode(system, payload, repair, limit)
        total += estimate_tokens(system + text)
        return outgoing, text

    with tempfile.TemporaryDirectory() as folder, patch.object(models.ModelRunner, "run", run), \
            patch.object(models, "prepare_input", prepare), patch.object(models, "compact_board_context", project):
        service = Service(Path(folder))
        key = service.create("开发一个四则运算计算器", RunConfig(
            workflow_mode="full", human_funnel=True, deliberation_tier="deliberate", concurrency=1))
        row = service.execute(key)
        for _ in range(12):
            if not (request := service.request(key)):
                break
            row = service.execute(key, _auto_answer(request))
        assert row["status"] == "completed", row
        return total, len(service.store.call_log(key))


def benchmark(count):
    before, calls = run_case(count, False)
    after, actual = run_case(count, True)
    assert calls == actual
    return dict(history=count, calls=calls, before=before, after=after,
                reduction=round(1 - after / before, 4))


if __name__ == "__main__":
    for size in (0, 64, 128):
        result = benchmark(size)
        print(json.dumps(result), flush=True)
        if size == 128:
            assert result["reduction"] >= 0.30
