from types import SimpleNamespace as NS

import httpx
import pytest
from assignment3.project import ProjectRepairError, generate_files

from integration import models
from integration.context_budget import project_report_context
from integration.schemas import Frame, RunConfig
from integration.service import Service


def test_report_bounds():
    title = "独立审查与遗留问题"
    original = "\n\n".join([f"- **一般**。{i} " + "建议" * 80 for i in range(400)] + ["- **重大**。不能漏"])
    report = {"接口": "原文", title: original}
    result = project_report_context({"输入设计规格": report}, 48000)["输入设计规格"]
    assert len(result[title]) < 4000 and "不能漏" in result[title] and report[title] == original
    assert result["接口"] == "原文"
    md = "## " + title + "\n" + original + "\n## 验收\n完整条件"
    compact = project_report_context({"已确认报告": md}, 48000)["已确认报告"]
    assert "不能漏" in compact and compact.endswith("## 验收\n完整条件") and len(compact) < 4000


@pytest.mark.parametrize("failure", [True, False])
def test_spec_stream(tmp_path, monkeypatch, failure):
    config = RunConfig(model="qwen4-max")
    service = Service(tmp_path)
    run = service.create("测试模型", config)
    service.store.begin(run)
    runner = models.ModelRunner(service.store, run, config)
    runner.routes["DRAFT"] = models.replace(runner.routes["DRAFT"], name="qwen4-max")
    sent = []

    def create(**kw):
        sent.append(kw)
        if failure:
            raise models.APITimeoutError(httpx.Request("POST", "https://example.invalid"))
        raw = Frame(audience="学生", goal="目标", constraints="本地").model_dump_json()
        for text, reason in [(raw[:6], None), (raw[6:], "stop")]:
            yield NS(usage=None, choices=[NS(delta=NS(content=text), finish_reason=reason)])
        yield NS(usage=NS(model_dump=lambda **_: {"total_tokens": 42}), choices=[])

    runner.client = NS(chat=NS(completions=NS(create=create)))
    if failure:
        with pytest.raises(models.ModelError, match="停止自动重试"):
            runner.run("requirements_spec", "user", {}, Frame)
        assert service.store.call_log(run)[0]["status"] == "unknown"
    else:
        assert runner.run("requirements_spec", "user", {}, Frame).goal == "目标"
        assert service.store.call_log(run)[0]["tokens"] == 42
    assert len(sent) == 1 and sent[0]["stream"] and sent[0]["timeout"] == 300


@pytest.mark.parametrize("block", [True, False])
def test_segments(tmp_path, monkeypatch, block):
    monkeypatch.setenv("SE_AGENTS_SEGMENTED_REVIEW", "1")
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("测试分段", config)
    service.store.begin(run)
    batches = []
    paths = ["app.py", "tests/test_app.py", "README.md"]

    def provider(phase, role, payload):
        if phase == "project_plan":
            return {"contracts": "入口与测试分开", "files": [
                {"path": p, "purpose": "实现", "dependencies": []} for p in paths]}
        if phase == "project_review":
            batches.append(list(payload["源码"]))
            return {"findings": [{"path": "README.md", "issue": "越界"}] if block else []}
        return {"content": "# valid\n"}

    monkeypatch.setattr(models, "mock_reply", provider)
    runner = models.ModelRunner(service.store, run, config)
    if block:
        with pytest.raises(ProjectRepairError):
            generate_files(runner, "测试", "规格", verify_locally=False)
        assert batches and all(b == ["app.py"] for b in batches)
    else:
        generate_files(runner, "测试", "规格", verify_locally=False)
        assert batches == [[p] for p in paths]
