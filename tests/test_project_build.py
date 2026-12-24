import json
import shutil
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import httpx
import pytest
from assignment3.acceptance import RuntimeAcceptance, validate_runtime_plan, verify_project
from assignment3.build_ui import summarize_build
from assignment3.project import (
    Plan,
    SourceFile,
    generate_files,
    recover_project,
    validate_plan,
    validate_source,
    write_project,
)
from openai import APITimeoutError

from integration import models
from integration.models import ModelRunner
from integration.reporting import export_markdown
from integration.schemas import Blackboard, ProjectBuild, RunConfig, TechnicalReport, digest
from integration.service import Service


def test_build_request_timeout_pauses_without_silent_retries(tmp_path, monkeypatch):
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("测试模型超时", config)
    service.store.begin(run)
    runner = ModelRunner(service.store, run, config)

    def timed_out(**kwargs):
        raise APITimeoutError(httpx.Request("POST", "https://example.invalid"))

    monkeypatch.setattr(runner, "client", SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=timed_out)),
    ))
    with pytest.raises(models.ModelError, match="调用模型超时"):
        runner.run("project_plan", "tech", {}, Plan)
    assert [row["diagnostic"] for row in service.store.call_log(run)] == ["请求超时"]


def test_python_build_resume_changes_request_after_timeout(tmp_path, monkeypatch):
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("测试构建继续", config)
    service.store.begin(run)
    attempts = []

    def provider(phase, role, payload):
        if phase == "project_plan":
            return {"contracts": "入口与测试分开", "files": [
                {"path": "app.py", "purpose": "入口", "dependencies": []},
                {"path": "tests/test_app.py", "purpose": "测试", "dependencies": ["app.py"]},
                {"path": "README.md", "purpose": "说明", "dependencies": []},
            ]}
        if phase == "project_review":
            return {"findings": []}
        path = payload["当前文件"]["path"]
        if path == "app.py":
            attempts.append(payload)
            if len(attempts) == 1:
                raise APITimeoutError(httpx.Request("POST", "https://example.invalid"))
        return {"content": "# valid\n"}

    monkeypatch.setattr(models, "mock_reply", provider)
    with pytest.raises(models.BuildModelTimeout):
        generate_files(ModelRunner(service.store, run, config), "点餐", "已确认方案", verify_locally=False)
    files, _, _, _ = generate_files(
        ModelRunner(service.store, run, config, resuming=True), "点餐", "已确认方案", verify_locally=False,
    )
    assert "app.py" in files
    assert "已确认报告" in attempts[0] and "已确认报告" not in attempts[1]
    assert attempts[0]["共享契约"] == attempts[1]["共享契约"]


def test_project_file_retry_gets_failing_source_line(tmp_path, monkeypatch):
    config = RunConfig()
    service = Service(tmp_path)
    run = service.create("文字笔记", config)
    service.store.begin(run)
    prompts = []

    def reply(phase, role, payload):
        prompts.append(payload)
        return {"content": "name = '笔记\n"} if len(prompts) == 1 else {"content": "name = '笔记'\n"}

    monkeypatch.setattr(models, "mock_reply", reply)
    model = ModelRunner(service.store, run, config)
    result = model.run("project_file", "tech", {}, SourceFile,
                       lambda output: validate_source("note.py", output))
    assert result.content == "name = '笔记'\n"
    diagnostic = service.store.call_log(run)[0]["diagnostic"]
    assert "第 1 行" in diagnostic and "name = '笔记" in diagnostic


@pytest.mark.parametrize(
    "test_body,expected",
    [
        ("def test_total(self): self.assertEqual(24 + 24, 48)", "passed"),
        ("def setUp(self): pass", "failed"),
    ],
)
def test_python_acceptance_uses_current_interpreter(tmp_path, monkeypatch, test_body, expected):
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("测试收银", config)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "must-not-reach-project")
    files = {
        "app/settings.py": "EXPECTED_TOTAL = 48\n",
        "app/server.py": (
            "import os, sqlite3\n"
            "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
            "from app.settings import EXPECTED_TOTAL\n"
            "assert 'DEEPSEEK_API_KEY' not in os.environ\n"
            "db = sqlite3.connect(os.environ['DB_PATH'])\n"
            "db.execute('CREATE TABLE orders (amount INTEGER)')\n"
            "db.executemany('INSERT INTO orders VALUES (?)', [(24,), (24,)])\n"
            "class Handler(BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        if self.path == '/health': assert self.headers.get('Cookie') == 'session=demo'\n"
            "        if self.path == '/anonymous': assert not self.headers.get('Cookie')\n"
            "        self.send_response(200)\n"
            "        self.send_header('Set-Cookie', 'session=demo; Path=/; HttpOnly')\n"
            "        self.send_header('Content-Type', 'application/json')\n"
            "        self.end_headers()\n"
            "        total = db.execute('SELECT SUM(amount) FROM orders').fetchone()[0]\n"
            "        assert total == EXPECTED_TOTAL\n"
            "        self.wfile.write(('{\"total\": %d}' % total).encode())\n"
            "HTTPServer((os.environ['HOST'], int(os.environ['PORT'])), Handler).serve_forever()\n"
        ),
        "tests/test_total.py": f"import unittest\nclass Orders(unittest.TestCase):\n    {test_body}\n",
    }
    plan = RuntimeAcceptance.model_validate(
        {
            "runtime": "python",
            "surface": "api",
            "entry": "app/server.py",
            "tests": ["tests/test_total.py"],
            "checks": [
                {"label": "账单", "path": "/total?area=东区", "fields": {"total": 48}},
                {"label": "服务可访问", "path": "/health"},
                {"label": "匿名访问", "path": "/anonymous", "headers": {"Cookie": ""}},
            ],
        }
    )
    result = verify_project(ModelRunner(service.store, run, config), files, plan, enabled=True)
    assert result.status == expected, result.output
    if expected == "passed":
        assert "通过：账单" in result.output
        assert "按 README 启动：python3 -m app.server" in result.output
        checks = [
            (event["subject"], event["state"]) for event in service.store.activities(run)
            if event["kind"] == "check"
        ]
        assert ("启动", "passed") in checks
        assert ("账单", "passed") in checks
    else:
        assert "tests/test_total.py 没有实际运行的测试用例" in result.output


def test_html_form_acceptance_verifies_saved_state_without_json_api(tmp_path):
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("笔记表单", config)
    files = {
        "app.py": """
import os
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs
import sqlite3
db = sqlite3.connect(os.environ["DB_PATH"])
db.execute("CREATE TABLE IF NOT EXISTS notes (body TEXT)")
notes = [row[0] for row in db.execute("SELECT body FROM notes")]
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=UTF-8')
        self.end_headers()
        self.wfile.write(escape(', '.join(notes)).encode())
    def do_POST(self):
        assert self.headers.get_content_type() == 'application/x-www-form-urlencoded'
        notes.append(parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())['note'][0])
        db.execute("INSERT INTO notes VALUES (?)", (notes[-1],))
        db.commit()
        self.send_response(303)
        self.send_header('Location', '/')
        self.end_headers()
if __name__ == '__main__':
    HTTPServer((os.environ['HOST'], int(os.environ['PORT'])), Handler).serve_forever()
""",
        "tests/test_notes.py": (
            "import unittest\nfrom app import notes\n"
            "class Notes(unittest.TestCase):\n"
            "    def test_initial_list(self): self.assertEqual(notes, [])\n"
        ),
    }
    plan = RuntimeAcceptance(
        runtime="python", surface="web", entry="app.py", tests=["tests/test_notes.py"],
        checks=[
            {"label": "保存笔记", "path": "/notes", "method": "POST", "status": 303,
             "form": {"note": "待办 1+2"}},
            {"label": "检查保存结果", "path": "/", "html": "待办 1+2"},
        ],
    )
    result = verify_project(ModelRunner(service.store, run, config), files, plan, enabled=True)
    assert result.status == "passed", result.output
    assert "通过：检查保存结果" in result.output
    plan.checks[1].capture["note"] = "$.notes[-1]"
    with pytest.raises(ValueError, match="JSON 字段点路径"):
        validate_runtime_plan(plan, set(files))


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node.js")
@pytest.mark.parametrize("expected_text, expected_status", [("借书", "passed"), ("还书", "failed")])
def test_static_acceptance_runs_real_tests_without_inventing_http(tmp_path, monkeypatch, expected_text, expected_status):
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("静态图书馆页面", config)
    monkeypatch.setenv("MODEL_API_KEY", "must-not-reach-tests")
    files = {
        "index.html": "<html><body><button>借书</button></body></html>",
        "tests/test_library.js": (
            "const {test} = require('node:test');\n"
            "const assert = require('node:assert/strict');\n"
            "const {readFileSync} = require('node:fs');\n"
            f"test('借书入口', () => assert.ok(readFileSync('index.html','utf8').includes('{expected_text}')));\n"
            "test('凭据隔离', () => assert.equal(process.env.MODEL_API_KEY, undefined));\n"
        ),
    }
    plan = RuntimeAcceptance(runtime="node", surface="static", entry="index.html", tests=["tests/test_library.js"])
    result = verify_project(ModelRunner(service.store, run, config), files, plan, enabled=True)
    if result.status == "not_run":
        pytest.skip(result.summary)
    assert result.status == expected_status, result.output
    assert "not ok" in result.output if expected_status == "failed" else "# pass 2" in result.output
    assert "HTTP" not in result.summary
    assert not any(event["subject"] == "启动" for event in service.store.activities(run))


@pytest.mark.parametrize("entry", ["./src/server.js", "node src/server.js", r"src\server.js"])
def test_project_plan_normalizes_node_entry_and_ignores_notes(entry):
    plan = Plan.model_validate(
        {
            "contracts": "查询账单合计",
            "note": "模型补充说明",
            "files": [
                {"path": path, "purpose": path, "dependencies": []}
                for path in ("package.json", "src/server.js", "tests/order.test.js", "README.md")
            ],
            "acceptance": {
                "surface": "api",
                "entry": entry,
                "tests": ["./tests/order.test.js"],
                "checks": [
                    {"label": "账单", "path": "/total", "fields": {"total": 48}},
                    {"label": "健康检查", "path": "/health"},
                ],
            },
        }
    )
    validate_plan(plan)
    assert plan.acceptance.entry == "src/server.js"
    assert plan.acceptance.tests == ["tests/order.test.js"]
    invalid = RuntimeAcceptance.model_validate(
        {**plan.acceptance.model_dump(), "entry": "npm start"}
    )
    with pytest.raises(ValueError, match="acceptance.entry='npm start'"):
        validate_runtime_plan(invalid, {item.path for item in plan.files})


def plan_files():
    return [
        {"path": "app.py", "purpose": "计算订单总价", "dependencies": []},
        {"path": "tests/test_app.py", "purpose": "覆盖点餐计价", "dependencies": ["app.py"]},
        {"path": "README.md", "purpose": "说明启动和测试", "dependencies": ["app.py"]},
    ]


def test_build_replans_checkpoints_incompatible_with_current_acceptance(tmp_path, monkeypatch):
    service = Service(tmp_path)
    config = RunConfig()
    idea, report = "笔记表单", "通过表单保存笔记。"
    run = service.create(idea, config)
    plan_input = {
        "原始想法": idea, "已确认报告": report, "用户确认的构建取舍": [], "已启用本机验收": False,
    }
    key = f"build_progress:{digest(plan_input)}:plan"
    plan = {
        "contracts": "笔记保存到本机", "files": plan_files(),
        "acceptance": {
            "surface": "web", "entry": "app.py", "tests": ["tests/test_app.py"],
            "checks": [
                {"label": "表单", "method": "POST", "path": "/save", "status": 303,
                 "body": "note=first"},
                {"label": "列表", "path": "/", "html": "first", "fields": {"note": "first"}},
            ],
        },
    }
    service.store.cache(run, key, json.dumps(plan))
    calls = []

    def reply(phase, role, payload):
        if phase == "project_plan":
            calls.append(phase)
            checks = plan["acceptance"]["checks"]
            return {**plan, "acceptance": {**plan["acceptance"], "checks": [
                {**checks[0], "body": None, "form": {"note": "first"}},
                {**checks[1], "fields": {}},
            ]}}
        if phase == "project_file":
            return {"content": ("# Notes\n\n<!-- project-startup -->\n"
                                if payload["当前文件"]["path"] == "README.md" else "pass\n")}
        return {"findings": []}

    monkeypatch.setattr(models, "mock_reply", reply)
    service.store.begin(run)
    runner = ModelRunner(service.store, run, config)
    generate_files(runner, idea, report, verify_locally=False)
    generate_files(runner, idea, report, verify_locally=False)
    assert calls == ["project_plan"]
    assert json.loads(service.store.cached(run, key))["acceptance"]["checks"][0]["form"] == {"note": "first"}


@pytest.mark.parametrize("existing_directory", [False, True])
def test_confirmed_report_builds_project(tmp_path, monkeypatch, existing_directory):
    for name in ("MODEL_API_KEY", "MODEL_BASE_URL", "MODEL_NAME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-token")
    service = Service(tmp_path / "workbench")
    original = Blackboard(
        idea="一个餐厅前台点餐程序",
        technical_report=TechnicalReport(
            model="设计模型", sections={"计价规则": "金额使用整数分。"}
        ),
        outcome="completed",
    )
    source_id = service.store.create(original, RunConfig(), "点餐程序")
    service.store.finish(source_id, "completed")
    target = tmp_path / "项目目录" / "点餐程序"
    if existing_directory:
        (target / "docs").mkdir(parents=True)
        (target / "docs" / "旧笔记.md").write_text("已有文件", encoding="utf-8")
    with pytest.raises(ValueError, match="报告版本"):
        service.create_build(source_id, 1, str(target))
    occupied = tmp_path / "已有文件"
    occupied.touch()
    with pytest.raises(ValueError, match="必须是可用的目录"):
        service.create_build(source_id, 0, str(occupied))
    run_id = service.create_build(source_id, 0, str(target))
    assert not (target / "app.py").exists()
    source = service.store.run(source_id)
    report = export_markdown(original, service.config(source_id), source, [])
    service.delete_run(source_id)

    review_rounds = []
    attempts_by_path = {}
    first_question = {
        "question": "点完菜后，是否需要前台确认再送到后厨？",
        "impact": "影响前台的提交步骤。",
        "default": "直接送到后厨",
        "options": ["直接送到后厨", "由前台确认后发送"],
    }
    second_question = {
        "question": "后厨是否优先看到最早的订单？",
        "impact": "影响排队显示。",
        "default": "最早的订单排在前面",
        "options": ["最早的订单排在前面", "最新的订单排在前面"],
        "paths": ["app.py"],
    }

    def reply(*, messages, **kwargs):
        system, user = (message["content"] for message in messages)
        payload = json.loads(user.split("\n上次校验问题：", 1)[0])
        is_patch = '"title":"SourcePatch"' in system
        if "澄清问题与建议默认值" in payload:
            phase = "project_probe"
        elif "当前文件" in payload:
            phase = "project_file"
        elif "审查轮次" in payload:
            phase = "project_review"
        else:
            phase = "project_plan"
        if phase == "project_probe":
            assert payload["已确认报告"] == original.technical_report.sections
        else:
            if is_patch:
                assert "已确认报告" not in payload
            else:
                assert payload["已确认报告"] == report
            if existing_directory:
                assert "由前台确认后发送" in payload["用户确认的构建取舍"][0]
        if phase == "project_probe":
            value = {"questions": [first_question] if existing_directory else []}
        elif phase == "project_plan":
            files = plan_files()
            files[1]["dependencies_note"] = "测试需要引用 app.total。"
            value = {
                "contracts": {"函数": ["app.total(prices)"], "金额单位": "分"},
                "files": files,
                "acceptance": {
                    "runtime": "python",
                    "surface": "api",
                    "entry": "app.py",
                    "tests": ["tests/test_app.py"],
                    "checks": [
                        {"label": "账单", "path": "/total", "fields": {"total": 950}},
                        {"label": "服务可访问", "path": "/health"},
                    ],
                },
            }
        elif phase == "project_file":
            assert payload["共享契约"]["金额单位"] == "分"
            path = payload["当前文件"]["path"]
            attempts_by_path[path] = attempts_by_path.get(path, 0) + 1
            if path == "app.py":
                if payload["修复意见"]:
                    assert payload["原文件"] == "1: def total(prices):\n2:     return prices[0]"
                    if existing_directory:
                        assert "最早的订单排在前面" in payload["修复意见"][1]
                        if attempts_by_path[path] == 2:
                            raise APITimeoutError(httpx.Request("POST", "https://example.invalid"))
                    body = "def total(prices):\n    return sum(prices)\n"
                else:
                    body = "def total(prices):\n    return prices[0]\n"
            elif path == "README.md":
                if "输出要求" not in payload:
                    return SimpleNamespace(
                        usage=None,
                        choices=[SimpleNamespace(
                            finish_reason="length", message=SimpleNamespace(content="")
                        )],
                    )
                assert payload["README 启动命令"] == "python3 ./app.py"
                body = "# 点餐程序\n\n<!-- project-startup -->\n"
            else:
                assert "app.py" in payload["依赖源码"]
                if not existing_directory and attempts_by_path[path] <= 3:
                    return SimpleNamespace(
                        usage=None,
                        choices=[SimpleNamespace(
                            finish_reason="stop", message=SimpleNamespace(
                                content=json.dumps({"note": "代码说明，没有源码"})
                            )
                        )],
                    )
                body = (
                    "from unittest import TestCase\nfrom app import total\n\n"
                    "class PriceTest(TestCase):\n"
                    "    def test_total(self):\n"
                    "        self.assertEqual(total([300, 650]), 950)\n"
                )
            value = ({"edits": [{"start_line": 2, "end_line": 2, "new": "    return sum(prices)"}]}
                     if is_patch else {"content": body, "note": "可忽略的附加说明"})
        else:
            assert phase == "project_review" and "你是质疑者" in system
            review_rounds.append(payload["审查轮次"])
            first = payload["审查轮次"] == 1
            assert ("sum(prices)" in payload["源码"]["app.py"]) != first
            value = {
                "findings": [{"path": "app.py", "issue": "应汇总所有菜品价格。"}] if first else []
            }
            if first and existing_directory:
                value["choice"] = second_question
        return SimpleNamespace(
            usage=None,
            choices=[SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=json.dumps(value))
            )],
        )

    monkeypatch.setattr(models, "OpenAI", lambda **kwargs: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=reply)), close=lambda: None
    ))
    run = service.execute(run_id)
    if existing_directory:
        assert run["status"] == "waiting_input"
        request = service.request(run_id)
        assert request["kind"] == "project_clarify"
        assert not (target / "app.py").exists()
        invalid = service.execute(run_id, chat=(request["id"], "选 3"))
        assert invalid["status"] == "waiting_input"
        run = service.execute(run_id, chat=(request["id"], "选 2"))
        assert run["status"] == "waiting_input"
        request = service.request(run_id)
        assert request["kind"] == "project_review_clarify"
        assert not (target / "app.py").exists()
        run = service.execute(run_id, chat=(request["id"], "你决定"))
        assert run["status"] == "failed" and "请求超时" in service.store.call_log(run_id)[-1]["diagnostic"]
        run = service.execute(run_id)
    else:
        assert run["status"] == "failed"
        assert "生成 tests/test_app.py 失败" in run["error"]
        assert "content：缺少必填字段" in run["error"]
        assert not target.exists()
        assert attempts_by_path == {"app.py": 1, "tests/test_app.py": 3}
        run = service.execute(run_id)
        assert attempts_by_path["tests/test_app.py"] == 4
        assert attempts_by_path["app.py"] == 2  # Initial generation and review repair only.
    board = service.store.board(run_id)
    assert run["status"] == "partial"
    assert board.project_result.acceptance.status == "not_run"
    assert review_rounds == [1, 2]
    events = Service(tmp_path / "workbench").store.activities(run_id)
    phases, file_progress = summarize_build(run, events, board.project_result)
    assert len(file_progress) == 3
    assert {item["状态"] for item in file_progress} == {"已完成"}
    assert phases[-2]["状态"] == "未运行"
    assert phases[-1]["状态"] == "已写入"
    assert any(event["kind"] == "file_repair" and event["subject"] == "app.py" for event in events)
    assert any(event["kind"] == "delivery" for event in events)
    if existing_directory:
        assert sum(event["state"] == "waiting_input" for event in events) == 3
        assert [event["subject"] for event in events if event["kind"] == "file"
                and event["state"] == "completed"] == ["app.py", "tests/test_app.py", "README.md"]
        assert len([event for event in events if event["kind"] == "plan"]) == 1
        assert len([event for event in events if event["kind"] == "review"
                    and event["subject"] == "第 1 轮"]) == 1
    else:
        assert any(event["kind"] == "file" and event["state"] == "failed" for event in events)
    if existing_directory:
        assert (target / "docs" / "旧笔记.md").read_text(encoding="utf-8") == "已有文件"
        assert [decision.kind for decision in board.decisions] == [
            "project_clarify", "project_review_clarify",
        ]
        contract = json.loads((target / "docs/project-contract.json").read_text(encoding="utf-8"))
        assert "由前台确认后发送" in contract["user_decisions"][0]
        assert "最早的订单排在前面" in contract["user_decisions"][1]
    assert (target / "docs/approved-design.md").read_text(encoding="utf-8") == report
    readme = (target / "README.md").read_text(encoding="utf-8")
    assert "```bash\npython3 ./app.py\n```" in readme
    assert "<!-- project-startup -->" not in readme
    assert board.project_result == recover_project(board.project_build, run_id)
    assert set(board.project_result.files) == {
        "app.py",
        "tests/test_app.py",
        "README.md",
        "docs/approved-design.md",
        "docs/build-checks.md",
        "docs/project-contract.json",
    }
    subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=target,
        check=True,
        timeout=10,
    )
    (target / "app.py").write_text("# 用户后续修改\n", encoding="utf-8")
    with pytest.raises(ValueError, match="无法确认属于本次构建"):
        recover_project(board.project_build, run_id)


@pytest.mark.parametrize(
    "path", ["../app.py", "README.md/sub.md", ".env", "docs", "CON.txt", "src/AUX", "name."]
)
def test_plan_rejects_unsafe_or_reserved_paths(path):
    files = plan_files()
    files.append({"path": path, "purpose": "额外文件", "dependencies": []})
    with pytest.raises(ValueError):
        validate_plan(Plan(contracts="共享约定", files=files))


def test_old_activity_log_remains_readable(tmp_path):
    database = tmp_path / "workshop.sqlite"
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE activities (
                id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, created REAL NOT NULL,
                detail TEXT NOT NULL, elapsed REAL
            );
            INSERT INTO activities(run_id, created, detail) VALUES ('old', 1, '历史构建日志');
        """)
    store = Service(tmp_path).store
    old, = store.activities("old")
    assert old["detail"] == "历史构建日志"
    assert old["kind"] is None


@pytest.mark.parametrize("symlink", [False, True])
def test_existing_project_conflict_preserves_directory(tmp_path, symlink):
    target = tmp_path / "project"
    target.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    if symlink:
        try:
            (target / "docs").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                pytest.skip("当前 Windows 用户没有创建符号链接的权限。")
            raise
        conflict = "docs"
    else:
        (target / "README.md").write_text("已有说明", encoding="utf-8")
        conflict = "README.md"
    build = ProjectBuild(
        source_run_id="source",
        source_revision=0,
        report_hash="hash",
        source_name="测试报告",
        source_report_partial=False,
        directory=str(target),
    )
    with pytest.raises(ValueError, match=conflict):
        write_project(build, "run", {"src/app.py": "pass", "README.md": "# 新说明"}, [], "# 方案")
    assert {item.name for item in target.iterdir()} == {conflict}
    assert not list(outside.iterdir())
    if not symlink:
        assert (target / conflict).read_text(encoding="utf-8") == "已有说明"


@pytest.mark.parametrize("representation", ["array", "mapping", "encoded_array", "encoded_mapping"])
def test_file_manifest_normalizes_only_complete_entries(representation):
    files = plan_files()
    value = files if representation.endswith("array") else {
        row["path"]: {key: val for key, val in row.items() if key != "path"} for row in files
    }
    if representation.startswith("encoded_"):
        value = json.dumps(value)
    plan = Plan.model_validate({"contracts": "固定业务契约", "files": value})
    validate_plan(plan)
    assert [row.model_dump() for row in plan.files] == files


@pytest.mark.parametrize("files", [
    "README.md\\napp.py", None, {"app.py": "应用入口"},
    {"app.py": {"path": "other.py", "purpose": "入口", "dependencies": []}},
])
def test_ambiguous_manifest_is_rejected_with_actionable_error(files):
    with pytest.raises(ValueError, match="files"):
        Plan.model_validate({"contracts": "业务契约", "files": files})


def test_normalized_manifest_still_enforces_paths_dependencies_and_test_files():
    for files in [
        {"../app.py": {"purpose": "入口", "dependencies": []},
         "README.md": {"purpose": "说明", "dependencies": []},
         "tests/test_app.py": {"purpose": "测试", "dependencies": []}},
        {row["path"]: {**row, "dependencies": ["not-generated.py"]} for row in plan_files()},
    ]:
        with pytest.raises(ValueError):
            validate_plan(Plan.model_validate({"contracts": "业务契约", "files": files}))


def test_single_test_path_is_normalized_without_accepting_test_commands():
    fields = {
        "runtime": "python", "surface": "web", "entry": "app.py",
        "tests": "./tests/test_app.py",
        "checks": [{"label": "首页", "path": "/", "html": "餐厅"},
                   {"label": "提交订单", "method": "POST", "path": "/orders", "form": {"dish": "rice"}, "html": "订单"}],
    }
    acceptance = RuntimeAcceptance.model_validate(fields)
    validate_runtime_plan(acceptance, {"app.py", "tests/test_app.py"})
    assert acceptance.tests == ["tests/test_app.py"]
    with pytest.raises(ValueError):
        validate_runtime_plan(RuntimeAcceptance.model_validate({**fields, "tests": "python -m unittest"}),
                              {"app.py", "tests/test_app.py"})


def test_project_plan_mapping_is_cached_as_validated_array(tmp_path, monkeypatch):
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("餐厅文件清单", config)
    service.store.begin(run)

    def provider(phase, role, payload):
        return {"contracts": "固定点餐接口", "files": {
            row["path"]: {key: val for key, val in row.items() if key != "path"} for row in plan_files()
        }}

    monkeypatch.setattr(models, "mock_reply", provider)
    runner = ModelRunner(service.store, run, config)
    first = runner.run("project_plan", "tech", {}, Plan, validate_plan)
    second = runner.run("project_plan", "tech", {}, Plan, validate_plan)
    assert first == second and len(service.store.call_log(run)) == 1
    assert isinstance(json.loads(service.store.cached_phase(run, "project_plan")[0][1])["files"], list)


def test_manifest_error_feedback_keeps_the_actionable_validator_message():
    from pydantic import ValidationError

    from integration.models import validation_detail

    with pytest.raises(ValidationError) as caught:
        Plan.model_validate({"contracts": "有效契约", "files": None})
    message = validation_detail(caught.value)
    assert "files" in message and "JSON 数组" in message and "dependencies" in message


def test_source_patch_applies_disjoint_edits_without_rewriting_other_code():
    from assignment3.project import SourcePatch, apply_source_patch

    original = "def total(prices):\n    return prices[0]\n\n# 保留其他功能\nlimit = 5\n"
    patch = SourcePatch(edits=[{"start_line": 2, "end_line": 2, "new": "    return sum(prices)"},
                               {"start_line": 5, "end_line": 5, "new": "limit = 10"}])
    output = apply_source_patch(original, patch)
    validate_source("app.py", output)
    assert output.content == original.replace("prices[0]", "sum(prices)").replace("limit = 5", "limit = 10")
    assert "# 保留其他功能" in output.content


@pytest.mark.parametrize("edits", [
    [{"start_line": 0, "end_line": 1, "new": "fix"}],
    [{"start_line": 2, "end_line": 3, "new": "x"}],
    [{"start_line": 2, "end_line": 1, "new": "x"}],
    [{"start_line": 1, "end_line": 2, "new": "x"}, {"start_line": 2, "end_line": 2, "new": "y"}],
    [{"start_line": 1, "end_line": 1, "new": "abc"}],
    [{"start_line": "1", "end_line": 1, "new": "x"}],
])
def test_source_patch_rejects_invalid_overlapping_and_noop_ranges(edits):
    from assignment3.project import SourcePatch, apply_source_patch

    with pytest.raises(ValueError):
        apply_source_patch("abc\na", SourcePatch(edits=edits))


def test_source_patch_preserves_syntax_checks():
    from assignment3.project import SourcePatch, apply_source_patch

    source = apply_source_patch("value = 1\n", SourcePatch(edits=[{"start_line": 1, "end_line": 1, "new": "value = '"}]))
    with pytest.raises(ValueError, match="语法错误"):
        validate_source("app.py", source)


def test_source_patch_keeps_untouched_crlf_and_no_final_newline():
    from assignment3.project import SourcePatch, apply_source_patch

    source = "first\r\nsecond\r\nthird"
    patch = SourcePatch(edits=[{"start_line": 2, "end_line": 2, "new": "middle"}])
    assert apply_source_patch(source, patch).content == "first\r\nmiddle\r\nthird"
    deletion = SourcePatch(edits=[{"start_line": 2, "end_line": 2, "new": ""}])
    assert apply_source_patch(source, deletion).content == "first\r\nthird"


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node.js")
@pytest.mark.parametrize("path, body", [
    ("app.js", "function bad() {"),
    ("app.html", "<html><body><script>function bad() {</script></body></html>"),
])
def test_source_rejects_javascript_truncated_inside_closed_html(path, body):
    with pytest.raises(ValueError, match="JavaScript 语法错误"):
        validate_source(path, SourceFile(content=body))


def test_invalid_cached_patch_is_regenerated_with_current_validator(tmp_path, monkeypatch):
    from assignment3.project import SourcePatch, apply_source_patch

    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("缓存补丁迁移", config)
    service.store.begin(run)
    replies = iter([
        {"edits": [{"start_line": 99, "end_line": 99, "new": "value = 2"}]},
        {"edits": [{"start_line": 1, "end_line": 1, "new": "value = 2"}]},
    ])
    monkeypatch.setattr(models, "mock_reply", lambda *args: next(replies))
    runner = ModelRunner(service.store, run, config)
    payload = {"原文件": "1: value = 1"}
    runner.run("project_patch", "tech", payload, SourcePatch)
    result = runner.run("project_patch", "tech", payload, SourcePatch,
                        lambda patch: apply_source_patch("value = 1\n", patch))
    assert apply_source_patch("value = 1\n", result).content == "value = 2\n"
    assert len(service.store.call_log(run)) == 2


@pytest.mark.parametrize("content", [
    "<!DOCTYPE html><html><body><script>function f(){",
    "<html><body><script>const a=1;</body></html>",
])
def test_incomplete_html_is_not_a_successful_source_file(content):
    with pytest.raises(ValueError, match="不完整|未闭合"):
        validate_source("index.html", SourceFile(content=content))


def test_complete_html_keeps_inline_application_logic():
    validate_source("index.html", SourceFile(content=
        "<!doctype html><html><body><button>点餐</button><script>const a=1;</script></body></html>"))


def test_old_incomplete_html_cache_is_replaced_and_then_reused(tmp_path, monkeypatch):
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("旧 HTML 缓存恢复", config)
    service.store.begin(run)
    bodies = iter(["<html><body><script>function broken(){", "<html><body>点餐<script>const a=1;</script></body></html>"])
    monkeypatch.setattr(models, "mock_reply", lambda *args: {"content": next(bodies)})
    runner = ModelRunner(service.store, run, config, resuming=True)
    runner.run("project_file", "tech", {}, SourceFile)
    def check(output):
        validate_source("index.html", output)
    repaired = runner.run("project_file", "tech", {}, SourceFile, check)
    reused = runner.run("project_file", "tech", {}, SourceFile, check)
    assert repaired == reused and "broken" not in repaired.content
    assert len(service.store.call_log(run)) == 2


def test_file_generation_deadline_is_bounded_by_remaining_task_budget(tmp_path):
    service = Service(tmp_path)
    config = RunConfig(max_seconds=300)
    run = service.create("完整源码请求预算", config)
    service.store.begin(run)
    _, timeout = service.store.reserve(run, "project_file:tech:1", "tech", "1", "1", 1, config)
    assert timeout == 180
    _, heavy_plan = service.store.reserve(run, "project_plan:tech:2", "tech", "2", "2", 1, config)
    assert heavy_plan == 180
    _, normal = service.store.reserve(run, "chat_frame:pm:3", "pm", "3", "3", 1, config)
    assert normal == 120
    _, remaining = service.store.reserve(run, "project_file:tech:4", "tech", "4", "4", 1,
                                         config.model_copy(update={"max_seconds": 10}))
    assert 0 < remaining <= 10


def test_incomplete_html_recovers_only_the_missing_script_tail(tmp_path):
    from assignment3.project import generate_files

    service = Service(tmp_path)
    run = service.create("点餐", RunConfig())
    report = "录入菜品并确认订单。"
    files = [
        {"path": "index.html", "purpose": "点餐界面", "dependencies": []},
        {"path": "tests/app.test.js", "purpose": "业务测试", "dependencies": ["index.html"]},
        {"path": "README.md", "purpose": "启动说明", "dependencies": ["index.html"]},
    ]
    plan_input = {"原始想法": "点餐", "已确认报告": report, "用户确认的构建取舍": [], "已启用本机验收": False}
    prefix = f"build_progress:{digest(plan_input)}:"
    service.store.cache(run, prefix + "plan", Plan(contracts="原生点餐", files=files).model_dump_json())
    calls = []

    class Runner:
        def __init__(self):
            self.store = service.store
            self.run_id = run
            self.config = SimpleNamespace(mode="api", concurrency=1)

        def run(self, phase, role, payload, schema, validate=None):
            calls.append(phase)
            if phase == "project_html_tail":
                assert payload["已保留的完整界面"].endswith('<button id="order">点餐</button>')
                answer = {"tail": '<script>document.getElementById("order").onclick=()=>{};</script></body></html>'}
            elif phase == "project_test_outline":
                answer = {"setup": "", "cases": [{"name": "smoke", "goal": "测试界面"}]}
            elif phase == "project_test_case":
                answer = {"content": "test('smoke',()=>{});"}
            elif phase == "project_file":
                assert payload["当前文件"]["path"] != "index.html"
                answer = {"content": "// test\n" if payload["当前文件"]["path"].endswith(".js") else "# 启动说明"}
            else:
                answer = {"findings": []}
            result = schema.model_validate(answer)
            if validate:
                validate(result)
            return result

    # Store the same progress key used by generate_files, simulating an old successful
    # response whose HTML actually stopped inside an embedded third-party bundle.
    from integration.schemas import canonical
    # Capture the requested file payload to derive its progress key without guessing.
    class SeedRunner(Runner):
        def run(self, phase, role, payload, schema, validate=None):
            if phase == "project_file" and payload["当前文件"]["path"] == "index.html":
                bad = '<html><body><button id="order">点餐</button><script>!function(){'
                service.store.cache(run, prefix + f"file:{digest(payload)}", canonical(bad))
                raise RuntimeError("seeded old response")
            return super().run(phase, role, payload, schema, validate)

    with pytest.raises(RuntimeError, match="seeded"):
        generate_files(SeedRunner(), "点餐", report, verify_locally=False)
    output, _, _, _ = generate_files(Runner(), "点餐", report, verify_locally=False)
    assert output["index.html"].endswith("</body></html>")
    assert "!function" not in output["index.html"]
    assert calls.count("project_html_tail") == 1


def test_chunked_test_generation_resumes_only_the_failed_group(tmp_path, monkeypatch):
    from assignment3.project import PlannedFile, generate_test_parts

    from integration.models import BuildModelTimeout

    service = Service(tmp_path)
    config = RunConfig(concurrency=1)
    run = service.create("分组测试恢复", config)
    service.store.begin(run)
    seen = []
    unavailable = True

    def provider(phase, role, payload):
        seen.append((phase, payload.get("本组测试", {}).get("name")))
        assert "已确认报告" not in payload
        assert "body{color:red}" not in str(payload)
        if phase == "project_test_outline":
            return {"setup": "import {test} from 'node:test'; import assert from 'node:assert/strict';",
                    "cases": [{"name": name, "goal": "验证实际业务结果"} for name in ["first", "second"]]}
        if payload["本组测试"]["name"] == "second" and unavailable:
            raise BuildModelTimeout("模拟分组请求超时")
        return {"content": f"test('{payload['本组测试']['name']}',()=>assert.equal(1,1));"}

    monkeypatch.setattr(models, "mock_reply", provider)
    runner = ModelRunner(service.store, run, config, resuming=True)
    entry = PlannedFile(path="tests/app.test.js", purpose="测试点餐", dependencies=["app.html"])
    dependencies = {"app.html": '<html><style>body{color:red}</style><body><script>const total=1;</script></body></html>'}
    with pytest.raises(BuildModelTimeout):
        generate_test_parts(runner, entry, dependencies, "业务约定", [])
    unavailable = False
    source = generate_test_parts(runner, entry, dependencies, "业务约定", [])
    assert seen.count(("project_test_outline", None)) == 1
    assert seen.count(("project_test_case", "first")) == 1
    assert seen.count(("project_test_case", "second")) == 2
    assert "test('first'" in source.content and "test('second'" in source.content


def test_existing_javascript_tests_are_also_repaired_in_groups(tmp_path):
    service = Service(tmp_path)
    run_id = service.create("修复测试环境", RunConfig())
    calls = []

    class Runner:
        store = service.store
        config = SimpleNamespace(mode="api", concurrency=1)

        def __init__(self):
            self.run_id = run_id

        def run(self, phase, role, payload, schema, validate=None):
            calls.append((phase, payload))
            if phase == "project_plan":
                answer = {"contracts": "借书按钮可点击", "files": [
                    {"path": path, "purpose": path, "dependencies": deps} for path, deps in [
                        ("index.html", []), ("tests/test_library.js", ["index.html"]), ("README.md", []),
                    ]
                ]}
            elif phase == "project_test_outline":
                answer = {"setup": "import {test} from 'node:test';", "cases": [{"name": "借书", "goal": "验证借书"}]}
            elif phase == "project_test_case":
                answer = {"content": "test('借书',()=>{});"}
            elif phase == "project_file":
                answer = {"content": "<html><body>借书</body></html>" if payload["当前文件"]["path"] == "index.html" else "# 使用"}
            else:
                assert phase == "project_review"
                answer = {"findings": [{"path": "tests/test_library.js", "issue": "DOM 模拟缺少事件接口"}]
                          if payload["审查轮次"] == 1 else []}
            result = schema.model_validate(answer)
            if validate:
                validate(result)
            return result

    files, _, _, _ = generate_files(Runner(), "借书系统", "已确认方案", verify_locally=False)
    outlines = [payload for phase, payload in calls if phase == "project_test_outline"]
    assert len(outlines) == 2
    repair = outlines[1]["上次测试及失败原因"]
    assert repair["修复意见"] == ["DOM 模拟缺少事件接口"]
    assert "test('借书'" in repair["原测试"]
    assert not any(phase == "project_patch" for phase, _ in calls)
    assert "test('借书'" in files["tests/test_library.js"]


def test_invalid_test_setup_does_not_start_case_generation(tmp_path, monkeypatch):
    from assignment3.project import PlannedFile, generate_test_parts

    if not __import__('shutil').which('node'):
        pytest.skip("Node syntax checking unavailable")
    service = Service(tmp_path)
    config = RunConfig()
    run = service.create("测试准备代码校验", config)
    service.store.begin(run)
    phases = []

    def provider(phase, role, payload):
        phases.append(phase)
        return {"setup": "const x = ;", "cases": [{"name": "a", "goal": "测试"}]}

    monkeypatch.setattr(models, "mock_reply", provider)
    with pytest.raises(models.ModelInvalidOutput, match="语法错误"):
        generate_test_parts(ModelRunner(service.store, run, config),
                            PlannedFile(path="tests/app.test.js", purpose="测试", dependencies=[]), {}, "约定", [])
    assert set(phases) == {"project_test_outline"}


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node.js")
@pytest.mark.parametrize("access, valid", [("ctx.state", False), ("runInContext('state', ctx)", True)])
def test_setup_execution_catches_undefined_vm_exports_without_credentials(monkeypatch, access, valid):
    from assignment3.project import PlannedFile, check_test_setup

    version = subprocess.check_output([shutil.which("node"), "--version"]).decode().strip()
    if tuple(map(int, version.removeprefix("v").split(".")[:2])) < (22, 18):
        pytest.skip("requires Node.js 22.18+")
    monkeypatch.setenv("MODEL_API_KEY", "must-not-reach-setup")
    setup = (
        "import {createContext,runInContext} from 'node:vm';\n"
        "if (process.env.MODEL_API_KEY) throw new Error('credential leaked');\n"
        "const ctx=createContext({}); runInContext('const state={items:[]}',ctx);\n"
        f"export const state={access};\n"
    )
    entry = PlannedFile(path="tests/test_page.js", purpose="页面状态", dependencies=[])
    if valid:
        check_test_setup(entry, setup, {})
    else:
        with pytest.raises(ValueError, match="导出 state 为 undefined"):
            check_test_setup(entry, setup, {})


def test_large_file_context_preserves_binding_sections():
    from assignment3.project import file_context

    report = "## 详细需求与验收标准\nR1\n## 接口与集成契约\nA1\n## 安全、并发与故障处理\nS1\n"
    report += "## 设计修订与复核\n修正内容\n## 任务排期\n" + "x" * 21000
    compact = file_context(report)
    assert all(item in compact for item in ["R1", "A1", "S1", "修正内容"])
    assert "任务排期" not in compact
    incomplete = report.replace("接口与集成契约", "未知标题")
    assert file_context(incomplete) == incomplete

def test_split_review_keeps_all_files_and_findings():
    from assignment3.project import Review, review_sources

    from integration.context_budget import ContextBudgetExceeded

    seen = []

    def run(task, role, payload, schema, validate):
        assert task == "project_review" and role == "devil"
        files = payload["源码"]
        if len(files) > 2:
            raise ContextBudgetExceeded("输入过长")
        seen.extend(files)
        return schema(findings=[{"path": p, "issue": "核对文件接口"} for p in files])

    sources = {f"{i}.py": str(i) for i in range(7)}
    review = review_sources(SimpleNamespace(run=run), {"源码": sources, "已确认报告": "需求"}, Review, None)
    assert seen == list(sources)
    assert [f.path for f in review.findings] == seen


def test_capture_cannot_supply_its_own_assertion():
    plan = RuntimeAcceptance.model_validate({
        "runtime": "python", "surface": "api", "entry": "app.py", "tests": ["tests/test_app.py"],
        "checks": [
            {"label": "登录", "path": "/login", "fields": {"token": "{{csrf}}"}, "capture": {"csrf": "token"}},
            {"label": "访问", "path": "/api"},
        ],
    })
    with pytest.raises(ValueError, match="尚未捕获"):
        validate_runtime_plan(plan, {"app.py", "tests/test_app.py"})


def test_plan_list_files_are_toposorted_and_invalid_field_path_is_reported():
    plan = Plan.model_validate({
        "contracts": "demo",
        "files": [
            {"path": "app/templates/list.html", "purpose": "模板", "dependencies": ["app/db.py"]},
            {"path": "app/db.py", "purpose": "数据库", "dependencies": []},
            {"path": "tests/test_app.py", "purpose": "测试", "dependencies": ["app/db.py"]},
            {"path": "README.md", "purpose": "说明", "dependencies": []},
        ],
    })
    validate_plan(plan)
    assert [f.path for f in plan.files] == [
        "app/db.py", "app/templates/list.html", "tests/test_app.py", "README.md",
    ]

    ordered = Plan.model_validate({
        "contracts": "demo",
        "files": [
            {"path": "app.py", "purpose": "入口", "dependencies": []},
            {"path": "tests/test_app.py", "purpose": "测试", "dependencies": ["app.py"]},
            {"path": "README.md", "purpose": "说明", "dependencies": []},
        ],
    })
    validate_plan(ordered)
    assert [f.path for f in ordered.files] == ["app.py", "tests/test_app.py", "README.md"]

    bad = RuntimeAcceptance.model_validate({
        "runtime": "python", "surface": "api", "entry": "app.py", "tests": ["tests/test_app.py"],
        "checks": [
            {"label": "列表", "path": "/api/list", "fields": {"$.items[0].name": "A"}},
            {"label": "健康", "path": "/api/health"},
        ],
    })
    with pytest.raises(ValueError, match=r"\$\.items\[0\]\.name"):
        validate_runtime_plan(bad, {"app.py", "tests/test_app.py"})

    kw_plan = Plan.model_validate({
        "contracts": "demo",
        "files": [
            {"path": "app/import/loader.py", "purpose": "导入器", "dependencies": []},
            {"path": "tests/test_app.py", "purpose": "测试", "dependencies": ["app/import/loader.py"]},
            {"path": "README.md", "purpose": "说明", "dependencies": []},
        ],
    })
    with pytest.raises(ValueError, match="保留关键字"):
        validate_plan(kw_plan)


def test_reverse_layer_dependencies():
    from assignment3.project import PlannedFile, partition_plan_layers

    files = [PlannedFile(path=p, purpose=p, dependencies=d) for p, d in [
        ("static/a.css", []), ("templates/a.html", ["static/a.css"]), ("db.py", []),
        ("app.py", ["templates/a.html", "db.py"]), ("tests/test_app.py", ["app.py"])]]
    layers = partition_plan_layers(files, None)
    assert [e.path for _, group in layers for e in group] == [
        "db.py", "static/a.css", "templates/a.html", "app.py", "tests/test_app.py"]


def test_layer_patch_before_tests(tmp_path, monkeypatch):
    config = RunConfig()
    service = Service(tmp_path)
    run = service.create("分层", config)
    service.store.begin(run)
    calls = []
    files = {"app.py": "from db import wrong", "db.py": "value = 1",
             "tests/test_app.py": "import app", "README.md": "# demo"}

    def reply(phase, role, payload):
        if phase == "project_plan":
            return {"contracts": "demo", "files": [
                {"path": p, "purpose": p, "dependencies": ["app.py"] if p == "db.py" else []} for p in files]}
        if phase == "project_file":
            path = payload["当前文件"]["path"]
            calls.append(path)
            return {"content": files[path]}
        if phase == "project_patch":
            calls.append("patch")
            assert "db.py" in payload["项目接口索引"]
            return {"edits": [{"start_line": 1, "end_line": 1, "new": "from db import value"}]}
        return {"findings": []}

    monkeypatch.setattr(models, "mock_reply", reply)
    result = generate_files(ModelRunner(service.store, run, config), "分层", "demo", verify_locally=False)
    assert calls.index("patch") < calls.index("tests/test_app.py")
    assert result[0]["app.py"] == "from db import value"


def test_repair_source_budget():
    from assignment3.contracts_check import build_interface_index
    from assignment3.project import select_repair_files

    from integration.context_budget import prepare_input

    files = {"app.py": "import db", "db.py": "def read(): pass", "tests/test_db.py": "import db",
             **{f"util{i}.py": "# " + "x" * 30000 for i in range(10)}}
    plan = SimpleNamespace(entry="app.py", tests=["tests/test_db.py"])
    selected = select_repair_files(files, 'File "C:/temp/db.py", line 1\nFAIL tests/test_db.py', plan)
    assert set(selected) == {"app.py", "db.py", "tests/test_db.py"}
    prepare_input("repair", {"源码": selected, "项目接口索引": build_interface_index(files)}, "", 4096)


@pytest.mark.parametrize(("passed", "skipped"), [(1, 0), (2, 1), (2, 0)])
def test_runtime_repair_rejects_test_shrink(tmp_path, monkeypatch, passed, skipped):
    from integration.schemas import ProjectAcceptance

    config = RunConfig()
    service = Service(tmp_path)
    run = service.create("防缩水", config)
    service.store.begin(run)
    outcomes = iter([
        ProjectAcceptance(status="failed", summary="failed", test_metrics={"passed": 2, "failed": 1}),
        ProjectAcceptance(status="passed", summary="ok", test_metrics={"passed": passed, "skipped": skipped})])
    monkeypatch.setattr("assignment3.project.verify_project", lambda *args: next(outcomes))
    files = {"index.html": "<html><body>demo</body></html>", "app.test.js": "// demo", "README.md": "# demo"}

    def reply(phase, role, payload):
        if phase == "project_plan":
            return {"contracts": "demo", "files": [
                {"path": p, "purpose": p, "dependencies": []} for p in files]}
        if phase == "project_file":
            return {"content": "# fixed" if payload["修复意见"] else files[payload["当前文件"]["path"]]}
        if phase == "project_runtime_repair":
            return {"findings": [{"path": "README.md", "issue": "修复测试说明"}]}
        return {"findings": []}

    monkeypatch.setattr(models, "mock_reply", reply)
    delivered, notes, _, result = generate_files(
        ModelRunner(service.store, run, config), "demo", "demo", verify_locally=True,
    )
    assert result.status == "failed" and "恢复被删测试与断言" in result.output
    if passed == 1:
        assert delivered == files and result.test_metrics["passed"] == 2
        assert any("通过数下降" in note for note in notes)


def test_mixed_truncation_and_invalid_json_resumes_compact_request(tmp_path, monkeypatch):
    config = RunConfig()
    service = Service(tmp_path)
    run = service.create("测试截断恢复", config)
    service.store.begin(run)
    runner = ModelRunner(service.store, run, config)
    payload = {"当前文件": {"path": "tests/test_app.py"}}
    diagnostics = ["模型输出被截断", "模型输出被截断", "整体输出：不是有效的结构化数据"]
    assert models.repeated_truncation(diagnostics)
    assert not models.repeated_truncation(diagnostics[1:])
    monkeypatch.setattr(models, "mock_reply", lambda *args: {"content": "pass"})
    runner.run("project_file", "tech", payload, SourceFile)
    task = service.store.call_log(run)[0]["task"]
    rows = [{"task": task, "diagnostic": msg, "status": "invalid_output"} for msg in diagnostics]
    monkeypatch.setattr(service.store, "call_log", lambda *args, **kwargs: rows)
    monkeypatch.setattr(service.store, "cached", lambda *args: None)
    monkeypatch.setattr(service.store, "cached_phase", lambda *args: [])
    with pytest.raises(models.ModelOutputTruncated):
        ModelRunner(service.store, run, config, resuming=True).run("project_file", "tech", payload, SourceFile)


def test_thread_failure_context_includes_connection_owner():
    from assignment3.project import select_repair_files

    files = {"db.py": "conn = sqlite3.connect(path)", "service.py": "self.connection = conn",
             "auth.py": "def login(conn): pass", "static/ui.js": "x" * 70000}
    context = select_repair_files(files, "SQLite objects created in a thread ... auth.py", None)
    assert set(context) == {"db.py", "service.py", "auth.py"}
    assert "self.connection = conn" in context["service.py"]


@pytest.mark.parametrize("improves", [True, False])
def test_repair_continues_only_while_making_progress(tmp_path, monkeypatch, improves):
    from integration.schemas import ProjectAcceptance

    service = Service(tmp_path)
    cfg = RunConfig()
    run = service.create("自动修复", cfg)
    service.store.begin(run)
    files = {"index.html": "<html><body>demo</body></html>", "app.test.js": "// tests", "README.md": "# demo"}
    checks = []

    def verify(*args):
        passed = len(checks) if improves else 0
        checks.append(passed)
        return ProjectAcceptance(status="passed" if passed == 5 else "failed", summary=f"round {len(checks)}",
                                 test_metrics={"passed": passed, "failed": 5 - passed})

    def reply(phase, role, payload):
        if phase == "project_plan":
            return {"contracts": "demo", "files": [
                {"path": p, "purpose": p, "dependencies": []} for p in files]}
        if phase == "project_file":
            return {"content": f"# update {len(checks)}" if payload["修复意见"] else files[payload["当前文件"]["path"]]}
        if phase == "project_runtime_repair":
            return {"findings": [{"path": "README.md", "issue": "同步更新"}]}
        return {"findings": []}

    monkeypatch.setattr("assignment3.project.verify_project", verify)
    monkeypatch.setattr(models, "mock_reply", reply)
    result = generate_files(ModelRunner(service.store, run, cfg), "demo", "demo", verify_locally=True)[-1]
    assert checks == (list(range(6)) if improves else [0, 0, 0])
    assert result.status == ("passed" if improves else "failed")
