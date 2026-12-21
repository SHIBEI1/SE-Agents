import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from assignment3.acceptance import (
    PYTHON_TESTS,
    ColdStartDirectory,
    RuntimeAcceptance,
    verify_project,
)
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


@pytest.mark.parametrize(("winerror", "failures", "expected"), [(32, 2, 3), (32, 8, 5), (5, 1, 1)])
def test_cold_start_directory_cleanup(monkeypatch, tmp_path, winerror, failures, expected):
    original = tempfile.TemporaryDirectory.cleanup
    calls = 0

    def cleanup(directory):
        nonlocal calls
        calls += 1
        if calls <= failures:
            error = PermissionError("locked")
            error.winerror = winerror
            raise error
        original(directory)

    directory = ColdStartDirectory(dir=tmp_path)
    monkeypatch.setattr(tempfile.TemporaryDirectory, "cleanup", cleanup)
    monkeypatch.setattr("assignment3.acceptance.time.sleep", lambda delay: None)
    if failures >= expected:
        with pytest.raises(PermissionError):
            directory.cleanup()
        original(directory)
    else:
        directory.cleanup()
    assert calls == expected
    assert not Path(directory.name).exists()


@pytest.mark.parametrize(("winerror", "failures", "expected"), [(32, 2, 3), (32, 8, 5), (5, 1, 1)])
def test_windows_cleanup_retries_only_transient_locks(tmp_path, winerror, failures, expected):
    # Run the isolated harness on every platform with a controlled cleanup failure.
    setup = f"""
import tempfile
calls = []
def cleanup(directory):
    calls.append(directory)
    if len(calls) <= {failures}:
        error = PermissionError("locked")
        error.winerror = {winerror}
        raise error
tempfile.TemporaryDirectory.cleanup = cleanup
"""
    case = f"""
import tempfile
import unittest

class Cleanup(unittest.TestCase):
    def test_lock(self):
        from __main__ import calls
        if {expected} > {failures}:
            tempfile.TemporaryDirectory.cleanup(None)
        else:
            with self.assertRaises(PermissionError):
                tempfile.TemporaryDirectory.cleanup(None)
        self.assertEqual(len(calls), {expected})
"""
    (tmp_path / "test_lock.py").write_text(case, encoding="utf8")
    harness = PYTHON_TESTS.replace('if sys.platform == "win32":', 'if True:')
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", setup + harness, "test_lock.py"],
        cwd=tmp_path, timeout=15, capture_output=True,
    )
    assert result.returncode == 0, result.stderr
