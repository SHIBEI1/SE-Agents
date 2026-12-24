import json
from types import SimpleNamespace as NS

import pytest
from orchestrator.agent_executor import _write_error

from integration import models
from integration.model_routes import resolve_model
from integration.reporting import export_json, export_markdown
from integration.schemas import Blackboard, Frame
from integration.secret_guard import MASK
from integration.service import Service


@pytest.fixture
def config(monkeypatch):
    for group in ["DRAFT", "REVIEW", "CODE"]:
        for suffix in ["BASE_URL", "NAME", "API_KEY"]:
            monkeypatch.delenv(f"MODEL_{group}_{suffix}", raising=False)
    monkeypatch.setenv("MODEL_BASE_URL", "https://default.invalid")
    monkeypatch.setenv("MODEL_API_KEY", "default-secret")
    monkeypatch.setenv("MODEL_NAME", "fallback")
    return models.configured_model()


def test_provider_selection_and_guard(config, monkeypatch, tmp_path):
    sent = []

    def client(api_key, base_url, **options):
        def create(model, **kwargs):
            sent.append((model, base_url, api_key))
            raw = Frame(audience="学生", goal="目标", constraints="本地").model_dump_json()
            return NS(usage=None, choices=[NS(finish_reason="stop", message=NS(content=raw))])
        return NS(close=lambda: None, chat=NS(completions=NS(create=create)))

    monkeypatch.setattr(models, "OpenAI", client)
    for group in ("DRAFT", "REVIEW", "CODE"):
        monkeypatch.setenv(f"MODEL_{group}_NAME", group.lower())
        monkeypatch.setenv(f"MODEL_{group}_BASE_URL", f"https://{group.lower()}.invalid")
        monkeypatch.setenv(f"MODEL_{group}_API_KEY", group + "-credential")
    service = Service(tmp_path)
    run = service.create("离线核对", config)
    service.store.begin(run)
    runner = models.ModelRunner(service.store, run, config)
    for phase, role in [("diverge", "pm"), ("score_feedback", "tech"), ("project_patch", "tech")]:
        runner.run(phase, role, {}, Frame)
    for secret in ["CODE-credential", "default-secret"]:
        with pytest.raises(models.ModelError, match="安全拦截"):
            runner.run("chat_frame", "pm", {"text": secret}, Frame)
    assert sent == [(g, f"https://{g}.invalid", g.upper() + "-credential")
                    for g in ("draft", "review", "code")]
    assert [r["model"] for r in service.store.call_log(run)] == ["draft", "review", "code"]
    runner.close()


def test_partial_config(config, monkeypatch):
    assert resolve_model(config, "DRAFT").name == "fallback"
    monkeypatch.setenv("MODEL_CODE_NAME", "coder")
    assert resolve_model(config, "CODE").key == "default-secret"
    assert resolve_model(config, "CODE").name == "coder"
    monkeypatch.setenv("MODEL_CODE_BASE_URL", "https://different.invalid")
    assert resolve_model(config, "CODE").endpoint == config.base_url


def test_clean_json_fence_and_transient_retry(config, monkeypatch, tmp_path):
    attempts = []

    def client(api_key, base_url, **options):
        def create(model, **kwargs):
            attempts.append(kwargs["messages"][1]["content"])
            if len(attempts) == 1:
                req = NS(method="POST", url=base_url, headers={})
                resp = NS(status_code=429, headers={"retry-after": "0.01"}, request=req, json=lambda: {})
                raise models.APIStatusError("rate limited", response=resp, body={"error": {"code": "rate_limit"}})
            raw = '```json\n' + Frame(audience="学生", goal="目标", constraints="本地").model_dump_json() + '\n```'
            return NS(usage=None, choices=[NS(finish_reason="stop", message=NS(content=raw))])
        return NS(close=lambda: None, chat=NS(completions=NS(create=create)))

    monkeypatch.setattr(models, "OpenAI", client)
    monkeypatch.setattr(models.time, "sleep", lambda _: None)
    service = Service(tmp_path)
    run = service.create("围栏与重试", config)
    service.store.begin(run)
    runner = models.ModelRunner(service.store, run, config)
    result = runner.run("project_plan", "tech", {"ok": True}, Frame)
    assert result.goal == "目标"
    assert len(attempts) == 2
    runner.close()


def test_first_truncation_adds_compact_instruction(config, monkeypatch, tmp_path):
    seen_prompts = []

    def client(api_key, base_url, **options):
        def create(model, **kwargs):
            seen_prompts.append(kwargs["messages"][1]["content"])
            if len(seen_prompts) == 1:
                return NS(usage=None, choices=[NS(finish_reason="length", message=NS(content='{"audience":"学'))])
            raw = Frame(audience="学生", goal="目标", constraints="本地").model_dump_json()
            return NS(usage=None, choices=[NS(finish_reason="stop", message=NS(content=raw))])
        return NS(close=lambda: None, chat=NS(completions=NS(create=create)))

    monkeypatch.setattr(models, "OpenAI", client)
    service = Service(tmp_path)
    run = service.create("首次截断紧凑提示", config)
    service.store.begin(run)
    runner = models.ModelRunner(service.store, run, config)
    result = runner.run("project_plan", "tech", {"ok": True}, Frame)
    assert result.audience == "学生"
    assert "被截断" in seen_prompts[1] and "精简注释" in seen_prompts[1]
    runner.close()


def test_problem_explore_normalizes_unambiguous_enum_aliases():
    import json

    raw = json.dumps({
        "observations": [
            {"category": "hypothesis", "text": "公开页面字段稳定", "origin": "hit",
             "source_ids": ["USER-IDEA"], "quote": None},
            {"category": "goal", "text": "减少白跑", "origin": "inferred",
             "source_ids": ["USER-IDEA"], "quote": None},
        ],
    })
    normalized = models._normalize_problem_observations(raw)
    assert normalized["observations"][0]["category"] == "assumptions"
    assert normalized["observations"][0]["origin"] == "hypothesis"
    assert normalized["observations"][1]["category"] == "goals"
    assert normalized["observations"][1]["origin"] == "inference"


def test_redaction(config, tmp_path, monkeypatch):
    key = "fake-review-key"
    monkeypatch.setenv("MODEL_REVIEW_API_KEY", key)
    service = Service(tmp_path)
    store = service.store
    run = store.create(Blackboard(idea="离线验证"), config, "日志测试")
    store.begin(run)
    call, _ = store.reserve(run, "score:tech:1", "tech", "i", "p", 10, config)
    store.end_call(call, "unknown", None, 1, diagnostic=key)
    store.activity(run, key)
    store.finish(run, "failed", key)
    assert store.call_log(run)[0]["diagnostic"] == store.run(run)["error"] == MASK
    assert key not in str(store.activities(run))
    _write_error(tmp_path, key, key)
    assert (tmp_path / "model-response.raw.txt").read_text() == MASK
    assert json.loads((tmp_path / "error.json").read_text())["error"] == MASK
    for render in (export_json, export_markdown):
        text = render(store.board(run), config, {**store.run(run), "name": key}, [])
        assert key not in text
        if render == export_json:
            assert json.loads(text)["name"] == MASK
