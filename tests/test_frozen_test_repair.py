"""回归：冻结验收测试默认禁止改写；仅在显式人工授权下可定向修复并留审计。"""

import pytest
from assignment3.project import ProjectRepairError, generate_files

from integration import models
from integration.models import ModelRunner
from integration.schemas import ProjectAcceptance, RunConfig
from integration.service import Service

PLAN = {
    "contracts": "入口与测试分开，测试使用 node:test",
    "files": [
        {"path": "index.html", "purpose": "静态入口页", "dependencies": []},
        {"path": "test/practice.test.js", "purpose": "交互验收测试", "dependencies": ["index.html"]},
        {"path": "README.md", "purpose": "启动说明", "dependencies": []},
    ],
    "acceptance": {"runtime": "node", "surface": "static", "entry": "index.html",
                   "tests": ["test/practice.test.js"]},
}
ORIGINAL_TEST = "const { test } = require('node:test');\ntest('初始', () => {});\n"
REPAIRED_TEST = "const { test } = require('node:test');\nconst assert = require('node:assert/strict');\ntest('修复', () => assert.equal(1, 1));\n"


def setup_run(tmp_path, monkeypatch, authorized):
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("冻结测试人工复核", config)
    service.store.begin(run)

    def provider(phase, role, payload):
        if phase == "project_plan":
            return PLAN
        if phase == "project_review":
            return {"findings": [
                {"path": "test/practice.test.js", "issue": "缺少 assert 导入，按审查意见定向修复"},
            ]}
        if phase == "project_file":
            path = payload["当前文件"]["path"]
            if path == "index.html":
                return {"content": (
                    "<html><body><div id='question'>1 + 1</div><input id='answer'>"
                    "<div id='result'></div><button id='next'>下一题</button>"
                    "<script>document.getElementById('next').addEventListener('click', () => {});</script>"
                    "</body></html>"
                )}
            if path == "README.md":
                return {"content": "# 说明\n\n在项目根目录执行 node --test 运行验收。\n"}
            return {"content": REPAIRED_TEST if payload.get("审查问题") else ORIGINAL_TEST}
        return {"findings": []}

    monkeypatch.setattr(models, "mock_reply", provider)
    monkeypatch.setattr("assignment3.project.verify_project", lambda *a, **k: ProjectAcceptance(
        status="passed", summary="模拟验收通过",
    ))
    if authorized:
        monkeypatch.setenv("SE_AGENTS_FROZEN_TEST_REPAIR", "1")
    else:
        monkeypatch.delenv("SE_AGENTS_FROZEN_TEST_REPAIR", raising=False)
    return service, run, ModelRunner(service.store, run, config)


def test_frozen_test_repair_rejected_by_default(tmp_path, monkeypatch):
    _, _, runner = setup_run(tmp_path, monkeypatch, authorized=False)
    with pytest.raises(ProjectRepairError, match="已冻结验收测试"):
        generate_files(runner, "四则运算练习", "已确认报告", verify_locally=True)


def test_human_authorized_repair_is_audited(tmp_path, monkeypatch):
    service, run, runner = setup_run(tmp_path, monkeypatch, authorized=True)
    files, _, _, acceptance = generate_files(runner, "四则运算练习", "已确认报告", verify_locally=True)
    assert "test/practice.test.js" in files
    assert acceptance.status == "passed"
    approvals = [row for row in service.store.activities(run)
                 if row["kind"] == "review" and row["state"] == "approved"]
    assert any("用户授权定向修复冻结测试" in row["detail"] for row in approvals)
