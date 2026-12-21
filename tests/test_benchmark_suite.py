import json
from types import SimpleNamespace

import pytest

from integration.schemas import RunConfig
from scripts import run_benchmark_suite as suite


def fake_run(idea, strategy, real=False):
    assert not real
    case = next(key for key, value in suite.ideas().items() if value == idea)
    tier, terms = suite.CASES[case]
    auto = strategy == "auto"
    return dict(strategy=strategy, selected_tier=tier if auto else "deliberate",
                stage="done", status="completed", spec_valid=True, plan_valid=True,
                requirements=list(terms), calls=10 if auto else 20, input_tokens=40 if auto else 80,
                output_tokens=10, cached_tokens=0, tokens=50 if auto else 90, unmetered=0)


def test_default_is_offline_and_both_reports_are_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(suite, "configured_model", lambda: pytest.fail("离线评测不应读取模型配置"))
    assert suite.configuration("auto", False).mode == "mock"
    monkeypatch.setattr(suite, "measure", fake_run)
    args = ["--check", "--output-dir", str(tmp_path)]
    assert suite.main(args) == 0
    data = json.loads((tmp_path / "benchmark.json").read_text(encoding="utf8"))
    md = (tmp_path / "benchmark.md").read_text(encoding="utf8")
    assert data["estimated"] and len(data["rows"]) == 6
    assert all(case in md for case in suite.CASES)
    assert data["savings_percent"]["01-calculator-or-todo"]["calls"] == 50
    assert suite.problems(data["rows"][:-1])
    monkeypatch.setattr(suite, "measure", lambda *a: {**fake_run(*a), "plan_valid": False})
    assert suite.main(args) == 1


@pytest.mark.parametrize("regression", [
    {"calls": 11}, {"input_tokens": 70}, {"tokens": 80}, {"unmetered": 1},
    {"selected_tier": "modular"}, {"requirements": ["校园查询"]}, {"spec_valid": False},
    {"status": "partial"},
])
def test_check_rejects_regressions(regression):
    rows = [{**fake_run(idea, strategy), "case": case}
            for case, idea in suite.ideas().items() for strategy in suite.STRATEGIES]
    rows[1].update(regression)
    assert suite.problems(rows)


def test_real_limits_and_manual_gates(monkeypatch):
    monkeypatch.setattr(suite, "configured_model", lambda: RunConfig(mode="deepseek"))
    config = suite.configuration("auto", True)
    assert config.mode == "deepseek" and config.auto_expand_budget is False
    assert config.concurrency == 1
    assert config.max_calls == 64 and config.max_tokens == 400_000 and config.max_seconds == 900
    monkeypatch.setattr(suite.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    with pytest.raises(SystemExit) as caught:
        suite.main(["--real"])
    assert caught.value.code == 2
    req = {"id": "r", "kind": "requirements_confirm", "payload": {"snapshot": "s"}}
    replies = iter(['{"stop": true}', "中止"])
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    with pytest.raises(ValueError, match="已停止"):
        suite.answer(req, True)
