import pytest
from assignment3.project import SourceFile, validate_source

from integration.models import retryable_provider_error


@pytest.mark.parametrize("status,detail,expected", [
    (401, "", False), (402, "", False), (404, "", False),
    (429, "insufficient_quota", False), (429, "rate limit", True),
    (503, "unavailable", True), (None, "timeout", True),
])
def test_provider_retry(status, detail, expected):
    assert retryable_provider_error(status, detail) is expected


@pytest.mark.parametrize("body", ["<main></main>", "<p>待实现</p>", "<h1>TODO</h1>"])
def test_empty_page(body):
    with pytest.raises(ValueError):
        validate_source("index.html", SourceFile(content=body))

@pytest.mark.parametrize("field,value", [("constraint_id", "HC-02"), ("option_version", 2), ("option_id", "B")])
def test_attestation_scope(field, value):
    from types import SimpleNamespace

    from assignment1.options import Feasibility, validate_feasibility

    from integration.schemas import Evidence

    option = SimpleNamespace(id="A", version=1, assumptions=[])
    evidence = Evidence(id="E", constraint_id="HC-01", option_id="A", option_version=1,
                        source="模拟", excerpt="测试确认", judgment="supported")
    board = SimpleNamespace(deliberation=None, frame=SimpleNamespace(constraints="计分定义"),
                            objections=[], evidence=[evidence])
    reply = Feasibility(options=[dict(option_id="A", option_version=1, checks=[
        dict(constraint_id="HC-01", basis="evidence", evidence_ids=["E"], result="PASS", rationale="定义已确认")
    ])])
    validate_feasibility(board, [option], reply)
    setattr(evidence, field, value)
    with pytest.raises(ValueError, match="关联当前方案"):
        validate_feasibility(board, [option], reply)


def test_provider_failure_does_not_rewrite(tmp_path):
    from types import SimpleNamespace

    from assignment3.project import generate_files

    from integration.arithmetic_fixture import fixture
    from integration.models import ProviderFailure
    from integration.schemas import RunConfig
    from integration.service import Service

    service = Service(tmp_path)
    key = service.create("终止补丁", RunConfig())
    calls = []

    class Runner:
        store = service.store
        run_id = key
        config = SimpleNamespace(mode="api", concurrency=1)

        def run(self, phase, role, payload, schema, validate=None):
            calls.append(phase)
            if phase == "project_patch":
                raise ProviderFailure("HTTP 402")
            if phase == "project_plan":
                value = fixture(phase, payload)
                value["files"][2]["path"] = "tests/test_math.py"
                value.pop("acceptance")
            elif phase == "project_review":
                value = {"findings": [{"path": "math.js", "issue": "接口待修复"}]}
            elif payload["当前文件"]["path"].endswith(".py"):
                value = {"content": "def test_math(): assert 2 + 3 == 5"}
            else:
                value = fixture(phase, payload)
            return schema.model_validate(value)

    with pytest.raises(ProviderFailure, match="402"):
        generate_files(Runner(), "四则", "测试", verify_locally=False)
    assert calls[-1] == "project_patch" and calls.count("project_patch") == 1


def test_report_resume_only_missing_chapter(tmp_path, monkeypatch):
    from test_funnel_contract import answer, start, to_scope

    from integration import models
    from integration.mock import mock_reply

    calls = []

    def provider(task, role, payload):
        calls.append(task)
        reply = mock_reply(task, role, payload)
        if task == "report_scope":
            reply["sections"].pop("关键流程与业务规则")
        return reply

    monkeypatch.setattr(models, "mock_reply", provider)
    service, key = start(tmp_path)
    to_scope(service, key)
    from assignment1 import scope_repair

    with monkeypatch.context() as patch:
        patch.setattr(scope_repair, "request", lambda *args: None)
        row = answer(service, key, choice="accept")
    before = service.store.board(key)
    assert service.can_recover_report(row, before)
    resumed = service.execute(key)
    after = service.store.board(key)
    assert resumed["stage"] == "plan_confirm"
    assert before.engineering.requirements_approval == after.engineering.requirements_approval
    assert "关键流程与业务规则" in after.technical_report.sections
    assert calls.count("report_scope") == calls.count("scope_repair") == 1
