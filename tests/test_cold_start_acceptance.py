import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest
from assignment3.acceptance import RuntimeAcceptance, verify_project
from assignment3.project import project_checks

from integration.models import ModelRunner
from integration.schemas import RunConfig
from integration.service import Service
from integration.task_execution import TaskReply


def test_reply():
    base = TaskReply.model_validate({"files": {"app.py": "a=1"}}).resolve(None)
    reply = TaskReply.model_validate({"patches": [{"path": "app.py", "find": "1", "replace": "2"}]})
    assert reply.resolve(base).files[0].content == "a=2"
    with pytest.raises(ValueError):
        reply.resolve(None)


@pytest.mark.parametrize("demo", ["marketplace", "restaurant-kiosk"])
def test_snapshot(demo, tmp_path, monkeypatch):
    if demo == "restaurant-kiosk" and not shutil.which("node"):
        pytest.skip("缺少 Node.js")
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    root = Path(__file__).resolve().parents[1] / "integration/demo_data" / demo
    files = {p.relative_to(root).as_posix(): p.read_bytes().decode()
             for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    plan = RuntimeAcceptance.model_validate(json.loads(files["docs/project-contract.json"])["acceptance"])
    service = Service(tmp_path)
    config = RunConfig()
    model = ModelRunner(service.store, service.create("复验", config), config)
    result = verify_project(model, files, plan, True)
    assert result.status == "passed", result.output
    snapshot = result.cold_start
    assert not Path(snapshot["directory"]).exists()
    assert snapshot["sha256"] == {p: hashlib.sha256(t.encode()).hexdigest() for p, t in files.items()}
    assert result.browser_smoke["status"] == "skipped" and result.browser_smoke["reason"]
    assert snapshot["snapshot_sha256"] in project_checks([], result)
    files["docs/project-contract.json"] = "{}"
    assert verify_project(model, files, plan, True).status == "failed"
