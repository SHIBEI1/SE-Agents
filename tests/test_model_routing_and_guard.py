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


def test_manual_recovery_after_truncation(config, tmp_path, monkeypatch):
    sent = []

    def create(**kw):
        sent.append(kw)
        return NS(usage=None, choices=[NS(finish_reason="length", message=NS(content="{"))])

    monkeypatch.setattr(models, "OpenAI", lambda **kw: NS(close=lambda: None, chat=NS(completions=NS(create=create))))
    service = Service(tmp_path)
    config = config.model_copy(update={"max_output_tokens": 8192})
    run = service.create("测试恢复", config)
    store = service.store
    store.begin(run)
    runner = models.ModelRunner(store, run, config)
    with pytest.raises(models.ModelOutputTruncated):
        runner.run("requirements_spec", "user", {}, Frame)
    store.finish(run, "failed", "截断")
    row = store.run(run)
    task = store.call_log(run)[-1]["task"]
    args = (run, row["revision"], row["config"], task, 16384, "压缩说明", "alternate", True)
    store.prepare_retry(*args)
    with pytest.raises(ValueError):
        store.prepare_retry(*args)
    updated = service.config(run)
    assert not updated.without_recovery().recovery_id
    store.begin(run)
    retry = models.ModelRunner(store, run, updated, resuming=True)
    with pytest.raises(models.ModelOutputTruncated):
        retry.run("requirements_spec", "user", {}, Frame)
    with pytest.raises(models.ModelError, match="请求次数上限"):
        retry.run("requirements_spec", "user", {}, Frame)
    assert [x["max_tokens"] for x in sent] == [8192] * 3 + [16384, 32768, 32768]
    assert all(x["model"] == "alternate" and "压缩说明" in x["messages"][1]["content"] for x in sent[3:])
    assert len(store.call_log(run)) == 6


def test_quota_rejection_no_retry(config, tmp_path, monkeypatch):
    import httpx

    def create(**kw):
        response = httpx.Response(429, request=httpx.Request("POST", "https://default.invalid"))
        raise models.APIStatusError("insufficient_quota", response=response, body=None)

    monkeypatch.setattr(models, "OpenAI", lambda **kw: NS(close=lambda: None, chat=NS(completions=NS(create=create))))
    service = Service(tmp_path)
    run = service.create("额度检查", config)
    service.store.begin(run)
    runner = models.ModelRunner(service.store, run, config)
    with pytest.raises(models.ModelError, match="额度或余额不足"):
        runner.run("requirements_spec", "user", {}, Frame)
    assert len(service.store.call_log(run)) == 1
