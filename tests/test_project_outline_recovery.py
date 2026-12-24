"""回归：续跑构建时 project_test_outline 重试耗尽后仍可定向恢复一次。

真实 API 重跑中该阶段同一 task 累计 3 次 invalid_output（DOM 模拟、setup 超长），
first_attempt == attempt_limit == 3，直接抛「已达到请求次数上限」，--resume 无法自愈。
"""

import pytest
from assignment3.project import TestFilePlan as OutlinePlan

import integration.models as models
from integration.models import ModelError, ModelRunner
from integration.schemas import RunConfig
from integration.service import Service

GOOD = {"setup": "export const ready = true;", "cases": [{"name": "首组", "goal": "验证初始状态"}]}
DIAGNOSTIC = "setup：文本长度超限（最多 8000 字符）"


def exhausted(service, config, run_id, monkeypatch):
    """Return the task key of an outline phase whose three attempts all failed."""
    payload = {"当前文件": "test/practice.test.js"}
    monkeypatch.setattr("integration.models.mock_reply", lambda *args: GOOD)
    ModelRunner(service.store, run_id, config).run("project_test_outline", "tech", payload, OutlinePlan)
    task = service.store.call_log(run_id)[0]["task"]
    cached = service.store.cached(run_id, task)
    if cached:
        service.store.invalidate_cached(run_id, task, cached)
    for _ in range(3):
        call_id, _ = service.store.reserve(run_id, task, "tech", "x", "y", 100, config)
        service.store.end_call(call_id, "invalid_output", None, 0.1, diagnostic=DIAGNOSTIC)
    return payload, task


def test_resumed_outline_gets_one_directed_retry(tmp_path, monkeypatch):
    service = Service(tmp_path)
    config = RunConfig()
    run_id = service.create("测试分组恢复", config)
    service.store.begin(run_id)
    payload, _ = exhausted(service, config, run_id, monkeypatch)
    before = len(service.store.call_log(run_id))
    seen = {}
    original = models.prepare_input

    def spy(system, request_payload, repair, limit):
        seen["repair"] = repair
        return original(system, request_payload, repair, limit)

    monkeypatch.setattr(models, "prepare_input", spy)
    result = ModelRunner(service.store, run_id, config, resuming=True).run(
        "project_test_outline", "tech", payload, OutlinePlan,
    )
    assert result.setup == GOOD["setup"]
    assert len(service.store.call_log(run_id)) == before + 1
    assert DIAGNOSTIC in seen["repair"]
    assert "3500 字符" in seen["repair"] and "index.html 全文" in seen["repair"]


def test_fresh_outline_keeps_retry_limit(tmp_path, monkeypatch):
    service = Service(tmp_path)
    config = RunConfig()
    run_id = service.create("测试分组不新增重试", config)
    service.store.begin(run_id)
    payload, _ = exhausted(service, config, run_id, monkeypatch)
    with pytest.raises(ModelError, match="已达到请求次数上限"):
        ModelRunner(service.store, run_id, config).run(
            "project_test_outline", "tech", payload, OutlinePlan,
        )
