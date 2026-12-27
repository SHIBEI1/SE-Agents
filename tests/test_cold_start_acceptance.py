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
    original = shutil.rmtree
    calls = 0

    def cleanup(path, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls <= failures:
            error = PermissionError("locked")
            error.winerror = winerror
            raise error
        original(path, *args, **kwargs)

    directory = ColdStartDirectory(dir=tmp_path)
    monkeypatch.setattr(shutil, "rmtree", cleanup)
    monkeypatch.setattr("assignment3.acceptance.time.sleep", lambda delay: None)
    if failures >= expected:
        with pytest.raises(PermissionError):
            directory.cleanup()
        original(directory.name)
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


@pytest.mark.parametrize("persistent", [True, False])
def test_restart_and_counts(tmp_path, persistent):
    app = """
import os, sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
db = sqlite3.connect(os.environ["DB_PATH"] if PERSIST else ":memory:")
db.execute("CREATE TABLE IF NOT EXISTS items (id INTEGER)")
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        db.execute("INSERT INTO items VALUES (1)")
        db.commit()
        self.send_response(201)
        self.end_headers()
        self.wfile.write(b'{"id":1}')
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"found":true}' if self.path == "/1" and db.execute(
            "SELECT id FROM items").fetchone() else b'{"found":false}')
HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), Handler).serve_forever()
"""
    files = {"app.py": app.replace("PERSIST", str(persistent)),
             "test_app.py": "import unittest\nclass Case(unittest.TestCase):\n def test_one(self): self.assertTrue(1)"}
    plan = RuntimeAcceptance(runtime="python", surface="api", entry="app.py", tests=["test_app.py"], checks=[
        {"label": "写入", "method": "POST", "path": "/", "status": 201, "capture": {"id": "id"}},
        {"label": "查询", "path": "/{{id}}", "fields": {"found": True}}])
    service = Service(tmp_path)
    config = RunConfig()
    outcome = verify_project(ModelRunner(service.store, service.create("复验", config), config), files, plan, True)
    assert outcome.test_metrics == {"passed": 1, "failed": 0, "skipped": 0}
    assert outcome.status == outcome.persistence_check["status"] == ("passed" if persistent else "failed")
    if not persistent:
        assert "服务重启后数据未持久化到 SQLite" in outcome.output


def test_tap_metrics():
    from assignment3.acceptance import parse_test_metrics

    assert parse_test_metrics("# pass 12\n# fail 3\n# skipped 2\n") == {"passed": 12, "failed": 3, "skipped": 2}


def test_browser_fallback_diagnostics(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from assignment3.acceptance import browser_smoke

    driver = MagicMock()
    driver.chromium.executable_path = str(tmp_path / "missing")
    browser = driver.chromium.launch.return_value
    page = browser.new_page.return_value
    callbacks = {}
    page.on.side_effect = callbacks.__setitem__

    def goto(url):
        callbacks["console"](SimpleNamespace(type="error", text="broken"))
        callbacks["response"](SimpleNamespace(status=404, url=url + "favicon.ico", request=SimpleNamespace(method="GET")))
        for status in (404, 500):
            callbacks["response"](SimpleNamespace(status=status, url=url, request=SimpleNamespace(method="GET")))

    page.goto.side_effect = goto
    monkeypatch.setitem(sys.modules, "playwright.sync_api", SimpleNamespace(sync_playwright=lambda: nullcontext(driver)))
    result = browser_smoke(SimpleNamespace(surface="web"), tmp_path, 8000, [])
    driver.chromium.launch.assert_called_once_with(headless=True, channel="msedge")
    assert result["status"] == "failed" and result["console_errors"] == ["broken"]
    assert [r["status"] for r in result["failed_requests"]] == [404, 500]


@pytest.mark.parametrize("persistent", [True, False])
@pytest.mark.parametrize("endpoint", ["/api/login", "/api/sessions"])
def test_restart_reauth_does_not_replay_business_write(tmp_path, persistent, endpoint):
    app = """
import os, sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
db = sqlite3.connect(os.environ["DB_PATH"] if PERSIST else ":memory:")
db.execute("CREATE TABLE IF NOT EXISTS records (id INTEGER)")
authenticated = False
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        global authenticated
        if self.path == "/api/login":
            authenticated = True
        else:
            db.execute("INSERT INTO records VALUES (1)")
            db.commit()
        self.send_response(200)
        self.end_headers()
    def do_GET(self):
        if self.path == "/home":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<main>Home</main>")
            return
        if not authenticated:
            self.send_response(302)
            self.send_header("Location", "/login?return=/")
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"count":%d}' % db.execute("SELECT COUNT(*) FROM records").fetchone()[0])
HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), Handler).serve_forever()
"""
    files = {"app.py": app.replace("PERSIST", str(persistent)),
             "test_app.py": "import unittest\nclass Case(unittest.TestCase):\n def test_one(self): self.assertTrue(1)"}
    plan = RuntimeAcceptance(runtime="python", surface="api", entry="app.py", tests=["test_app.py"], checks=[
        {"label": "登录", "method": "POST", "path": endpoint},
        {"label": "新增", "method": "POST", "path": "/add"},
        {"label": "查询", "path": "/", "fields": {"count": 1}},
        {"label": "首页", "path": "/home", "html": "Home"}])
    files["app.py"] = files["app.py"].replace("/api/login", endpoint)
    service = Service(tmp_path)
    config = RunConfig()
    outcome = verify_project(ModelRunner(service.store, service.create("重登", config), config), files, plan, True)
    assert outcome.status == outcome.persistence_check["status"] == ("passed" if persistent else "failed")
    assert outcome.persistence_check["label"] == "查询"
    assert outcome.output.count("通过：登录") == 2
    assert outcome.output.count("通过：新增") == 1
    if persistent:
        assert outcome.persistence_check["reauthenticated"]


def test_cold_start_when_temp_falls_back_to_workspace(tmp_path, monkeypatch):
    from assignment3.acceptance import cold_start_directory

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(tempfile, "tempdir", str(workspace))
    monkeypatch.setattr(Path, "home", lambda: workspace)
    with cold_start_directory() as directory:
        assert Path(directory).parent == tmp_path
    assert not Path(directory).exists()


def test_caught_sqlite_thread_error_reaches_repair_log(tmp_path):
    (tmp_path / "test_db.py").write_text("""
import unittest, sqlite3, threading
class Example(unittest.TestCase):
    def test_login(self):
        db = sqlite3.connect(":memory:")
        def request():
            try:
                db.execute("SELECT 1")
            except sqlite3.DatabaseError:
                pass
        worker = threading.Thread(target=request)
        worker.start()
        worker.join()
        db.close()
        self.fail("DB_ERROR")
""", encoding="utf8")
    result = subprocess.run([sys.executable, "-I", "-S", "-c", PYTHON_TESTS, "test_db.py"],
                            cwd=tmp_path, capture_output=True, timeout=10)
    assert result.returncode == 1
    assert b"SQLite objects created in a thread" in result.stdout and b"test_db.py" in result.stdout


def test_browser_smoke_ignores_expected_unauthenticated_session_401(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from assignment3.acceptance import browser_smoke

    driver = MagicMock()
    driver.chromium.executable_path = str(tmp_path / "missing")
    browser = driver.chromium.launch.return_value
    page = browser.new_page.return_value
    page.locator.return_value.count.return_value = 0
    page.evaluate.return_value = False
    callbacks = {}
    page.on.side_effect = callbacks.__setitem__

    def goto(url):
        callbacks["response"](SimpleNamespace(
            status=401, url="http://127.0.0.1:8000/api/admin/session",
            request=SimpleNamespace(method="GET"),
        ))
        return SimpleNamespace(ok=True, status=200)

    page.goto.side_effect = goto
    monkeypatch.setitem(sys.modules, "playwright.sync_api", SimpleNamespace(sync_playwright=lambda: nullcontext(driver)))
    result = browser_smoke(SimpleNamespace(surface="web"), tmp_path, 8000, ["/admin"])
    assert result["status"] == "passed"


def test_cold_start_ignore_lock_error_preserves_passed_result(tmp_path, monkeypatch):
    app = """
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true}')
HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), Handler).serve_forever()
"""
    files = {
        "app.py": app,
        "test_app.py": "import unittest\nclass Case(unittest.TestCase):\n def test_one(self): self.assertTrue(1)\n",
    }
    plan = RuntimeAcceptance(
        runtime="python", surface="api", entry="app.py", tests=["test_app.py"],
        checks=[
            {"label": "健康检查", "path": "/api/health", "fields": {"ok": True}},
            {"label": "二次检查", "path": "/api/health"},
        ],
    )
    created_dirs = []
    real_rmtree = shutil.rmtree

    def locked_rmtree(path, *args, **kwargs):
        created_dirs.append(path)
        err = PermissionError("locked")
        err.winerror = 32
        raise err

    monkeypatch.setattr(shutil, "rmtree", locked_rmtree)
    monkeypatch.setattr("assignment3.acceptance.time.sleep", lambda _: None)
    service = Service(tmp_path)
    config = RunConfig()
    try:
        outcome = verify_project(ModelRunner(service.store, service.create("锁目录测试", config), config), files, plan, True)
        assert outcome.status == "passed", outcome.output
    finally:
        for path in set(created_dirs):
            real_rmtree(path, ignore_errors=True)


def test_http_check_failure_includes_expected_actual_and_body_snippet(tmp_path):
    app = """
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/mismatch":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "closed"}')
            return
        self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"error": "UNAUTHORIZED_DETAIL"}')
HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), Handler).serve_forever()
"""
    files = {
        "app.py": app,
        "test_app.py": "import unittest\nclass Case(unittest.TestCase):\n def test_one(self): self.assertTrue(1)\n",
    }
    service = Service(tmp_path)
    config = RunConfig()
    runner = ModelRunner(service.store, service.create("详化诊断", config), config)

    mismatch_plan = RuntimeAcceptance(
        runtime="python", surface="api", entry="app.py", tests=["test_app.py"],
        checks=[
            {"label": "状态字段", "path": "/api/mismatch", "fields": {"status": "open"}},
            {"label": "占位", "path": "/api/mismatch"},
        ],
    )
    mismatch_result = verify_project(runner, files, mismatch_plan, True)
    assert mismatch_result.status == "failed"
    assert "期望 'open'，实际 'closed'" in mismatch_result.summary

    status_plan = RuntimeAcceptance(
        runtime="python", surface="api", entry="app.py", tests=["test_app.py"],
        checks=[
            {"label": "需鉴权", "path": "/api/secret", "status": 200, "fields": {"ok": True}},
            {"label": "占位", "path": "/api/mismatch"},
        ],
    )
    status_result = verify_project(runner, files, status_plan, True)
    assert status_result.status == "failed"
    assert "UNAUTHORIZED_DETAIL" in status_result.summary


def test_cold_start_directory_prefers_env_and_rejects_workspace_subdir(tmp_path, monkeypatch):
    from assignment3.acceptance import cold_start_directory

    workspace = tmp_path / "workspace"
    inside = workspace / "inside_tmp"
    outside = tmp_path / "custom_outside_tmp"
    inside.mkdir(parents=True)
    outside.mkdir(parents=True)
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setenv("SE_AGENTS_COLD_START_DIR", str(inside))
    monkeypatch.setenv("TEMP", str(outside))
    monkeypatch.setenv("TMP", str(outside))
    with cold_start_directory() as created:
        path = Path(created).resolve()
        assert path.parent == outside.resolve()
        assert not path.is_relative_to(workspace.resolve())

    preferred = tmp_path / "preferred_outside"
    preferred.mkdir()
    monkeypatch.setenv("SE_AGENTS_COLD_START_DIR", str(preferred))
    with cold_start_directory() as created:
        assert Path(created).resolve().parent == preferred.resolve()


def test_verify_project_surfaces_swallowed_500_exception_from_tests(tmp_path):
    routes_mod = """
def _invoke(handler, a, b, c, d, q):
    return handler(a, b, c, d, q)

def dispatch():
    handler = lambda a, b, c, d: (200, "ok")
    return _invoke(handler, 1, 2, 3, 4, "")
"""
    app = """
import json, os
from http.server import BaseHTTPRequestHandler, HTTPServer
import routes_mod

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_GET(self):
        try:
            code, body = routes_mod.dispatch()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": True, "data": body}).encode())
        except Exception:
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": False, "error": "INTERNAL_ERROR"}).encode())

if __name__ == "__main__":
    HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), Handler).serve_forever()
"""
    test_app = """
import threading, unittest, urllib.error, urllib.request
from http.server import HTTPServer
import app as app_mod

class Case(unittest.TestCase):
    def test_swallowed_500(self):
        server = HTTPServer(("127.0.0.1", 0), app_mod.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/test", timeout=3)
            self.assertEqual(ctx.exception.code, 200)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
"""
    files = {"routes_mod.py": routes_mod, "app.py": app, "test_app.py": test_app}
    service = Service(tmp_path)
    config = RunConfig()
    runner = ModelRunner(service.store, service.create("捕获吞掉500", config), config)
    plan = RuntimeAcceptance(
        runtime="python", surface="api", entry="app.py", tests=["test_app.py"],
        checks=[
            {"label": "主接口", "path": "/api/test", "status": 200, "fields": {"ok": True}},
            {"label": "占位", "path": "/api/test", "status": 200},
        ],
    )
    result = verify_project(runner, files, plan, True)
    assert result.status == "failed"
    assert "TypeError" in result.output
    assert "routes_mod.py" in result.output


def test_browser_smoke_checks_form_422_field_error_rendering(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from assignment3.acceptance import browser_smoke

    def run_case(page_text: str):
        driver = MagicMock()
        driver.chromium.executable_path = str(tmp_path / "missing")
        browser = driver.chromium.launch.return_value
        page = browser.new_page.return_value
        callbacks = {}
        page.on.side_effect = callbacks.__setitem__

        form = MagicMock()
        form.is_visible.return_value = True
        pwd_loc = MagicMock()
        pwd_loc.count.return_value = 1
        submit_loc = MagicMock()
        submit_loc.count.return_value = 1
        text_loc = MagicMock()
        text_loc.count.return_value = 1

        def form_locator(selector):
            if "password" in selector:
                return pwd_loc
            if "submit" in selector:
                return submit_loc
            return text_loc

        form.locator.side_effect = form_locator

        forms_loc = MagicMock()
        forms_loc.count.return_value = 1
        forms_loc.nth.return_value = form

        def page_locator(selector):
            if selector == "form":
                return forms_loc
            loc = MagicMock()
            loc.count.return_value = 0
            return loc

        page.locator.side_effect = page_locator

        def click_submit():
            resp = SimpleNamespace(
                status=422,
                url="http://127.0.0.1:8000/api/register",
                request=SimpleNamespace(method="POST"),
                json=lambda: {
                    "ok": False,
                    "error": {
                        "code": "422 VALIDATION_ERROR",
                        "message": "注册字段校验失败",
                        "fields": {"password": "密码长度不能少于 6 位"},
                    },
                },
            )
            callbacks["response"](resp)

        submit_loc.first.click.side_effect = click_submit
        page.goto.return_value = SimpleNamespace(ok=True, status=200)
        page.evaluate.side_effect = lambda script: False if "scrollWidth" in script else page_text
        monkeypatch.setitem(sys.modules, "playwright.sync_api", SimpleNamespace(sync_playwright=lambda: nullcontext(driver)))
        return browser_smoke(SimpleNamespace(surface="web"), tmp_path, 8000, ["/login"])

    bad = run_case("注册字段校验失败")
    assert bad["status"] == "failed"
    assert "error.fields" in bad["reason"]

    good = run_case("注册字段校验失败：密码长度不能少于 6 位")
    assert good["status"] == "passed"
