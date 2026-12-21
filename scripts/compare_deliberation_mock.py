"""Run from the checkout root. Only uses the offline test provider."""
import json
import sys
import tempfile
from pathlib import Path

root = Path.cwd()
sys.path[:0] = [str(root / path) for path in (".", "assignment-1", "assignment-2/src", "assignment-3", "tests")]

from test_human_funnel import _auto_answer  # noqa: E402

from integration.schemas import RunConfig  # noqa: E402
from integration.service import Service  # noqa: E402


def run(idea):
    with tempfile.TemporaryDirectory() as folder:
        service = Service(Path(folder))
        config = RunConfig(
            workflow_mode="full", mode="mock", human_funnel=True, decision_policy=True,
            max_calls=100, max_tokens=800_000, validation_reserve_fraction=0.15, max_output_tokens=4096,
        )
        identifier = service.create(idea, config)
        row = service.execute(identifier)
        stops = []
        for _ in range(20):
            request = service.request(identifier)
            if not request:
                break
            stops.append(request["kind"])
            row = service.execute(identifier, _auto_answer(request), demo=True)
        metrics = service.store.stage_metrics(identifier)
        ledger = service.store.board(identifier).deliberation
        return {
            "selected_tier": getattr(ledger, "selected_tier", None),
            "idea": idea, "status": row["status"], "stops": stops, "estimated": True,
            "totals": {k: sum(v.get(k, 0) for v in metrics.values())
                       for k in ("calls", "input_tokens", "output_tokens", "tokens", "cached_tokens")},
        }


if __name__ == "__main__":
    for case in ("校园自习空间查询系统", "个人待办事项管理系统", "多用户会议室预约系统"):
        print(json.dumps(run(case), ensure_ascii=False), flush=True)
