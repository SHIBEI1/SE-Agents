from assignment3.contracts_check import build_interface_index, check_cross_file_contracts


def test_interfaces_and_contracts():
    files = {
        "db.py": 'SQL="CREATE TABLE IF NOT EXISTS orders(id int)"\nclass DB:\n def save(self): pass\n'
                 'def create(db, payload): return payload == "/api/orders"',
        "app.py": "from db import create, DB, SQL",
        "index.html": '<form action="/" id="order"><script src="app.js"></script></form>',
        "app.js": """export function init(){fetch('/api/orders'); document.getElementById('order')}""",
    }
    index = build_interface_index(files)
    assert index["db.py"] == dict(exports=["DB", "DB.save", "create(db, payload)", "SQL"],
                                  tables=["orders"], routes=["/api/orders"])
    assert index["index.html"]["element_ids"] == ["order"]
    assert index["index.html"]["script_srcs"] == ["app.js"]
    assert index["app.js"]["exports"] == ["init"]
    assert index["app.js"]["api_calls"] == ["/api/orders"]
    assert not check_cross_file_contracts(files)
    files["app.py"] = "from db import missing"
    files["index.html"] = '<script src="later.js"></script>'
    files["app.js"] += "fetch('/api/missing')"
    assert {i["code"] for i in check_cross_file_contracts(files)} == {
        "missing_local_symbol", "missing_static_asset", "missing_dom_id", "unmatched_api_route"}
    assert len(check_cross_file_contracts(files, known_paths={"later.js"})) == 3
    assert build_interface_index({"broken.py": "def ("}) == {"broken.py": {}}


def test_package_precedes_same_named_entry():
    from types import SimpleNamespace

    from assignment3.project import backend_smoke

    files = {"app.py": "entry_only = 1", "app/__init__.py": "from . import auth",
             "app/auth.py": "enabled = True", "scripts/init_db.py": "from app import auth"}
    assert not check_cross_file_contracts(files)
    files["scripts/init_db.py"] = "from app import entry_only"
    issue, = check_cross_file_contracts(files)
    assert "app/__init__.py" in issue["issue"]
    files["app.py"] = "raise ValueError('entry broken')"
    assert "entry broken" in backend_smoke(files, SimpleNamespace(runtime="python", entry="app.py"))


def test_html_inline_script_and_local_src_modules():
    from assignment3.project import (
        Finding,
        _file_engineering_context,
        _format_review_note,
        _local_python_modules,
    )

    files = {
        "index.html": '<html><body><button id="go">Go</button><script>'
                      'fetch("/api/items"); document.getElementById("missing");</script></body></html>',
        "src/app.py": "import db",
        "src/db.py": "def query(): return '/api/items'",
    }
    index = build_interface_index(files)
    assert index["index.html"]["api_calls"] == ["/api/items"]
    assert index["index.html"]["dom_ids"] == ["missing"]
    codes = {i["code"] for i in check_cross_file_contracts(files)}
    assert "missing_dom_id" in codes
    assert "unmatched_api_route" in codes
    assert "db" in _local_python_modules(set(files))
    ctx = _file_engineering_context(
        "src/app.py",
        {
            "modules": [{"id": "M1", "name": "核心", "responsibility": "r", "requirement_ids": ["R1"]}],
            "interfaces": [], "entities": [],
            "tasks": [{"id": "T1", "title": "实现", "kind": "code", "requirement_ids": ["R1"],
                       "module_ids": ["M1"], "deliverables": ["src/app.py"],
                       "done_criteria": ["返回 200"], "test_cases": []}],
        },
    )
    assert ctx["关联任务与完成标准"][0]["done_criteria"] == ["返回 200"]
    assert _format_review_note(Finding(path="src/app.py", issue="可拆分函数", severity="minor")).startswith("[建议] ")
    assert not _format_review_note(Finding(path="src/app.py", issue="启动崩溃", severity="blocking")).startswith("[建议] ")
    from types import SimpleNamespace

    from assignment3.project import _blame_smoke_failure, backend_smoke

    tb = (
        'Traceback (most recent call last):\n'
        '  File "C:\\tmp\\app.py", line 10, in <module>\n'
        '  File "C:\\tmp\\db.py", line 42, in init_db\n'
        'sqlite3.OperationalError: syntax error\n'
    )
    assert _blame_smoke_failure({"app.py": "", "db.py": ""}, "app.py", tb) == "db.py"
    tb_redacted = 'File "<tmp>/db.py", line 42, in init_db\nsqlite3.OperationalError: syntax error\n'
    assert _blame_smoke_failure({"app.py": "", "db.py": ""}, "app.py", tb_redacted) == "db.py"
    err = backend_smoke(
        {"app.py": "raise ValueError('boom')"},
        SimpleNamespace(runtime="python", entry="app.py"),
    )
    assert "se-backend-" not in err and "boom" in err


def test_dict_routes_and_popen_pipe_detection():
    files = {
        "routes/public.py": 'PUBLIC_ROUTES = {"/api/spaces": "list", "/api/health": "health"}\n',
        "routes/admin.py": 'ROUTES = {("POST", "/api/admin/login"): "login"}\n',
        "static/app.js": "fetch('/api/spaces'); fetch('/api/admin/login');",
        "tests/test_bad.py": (
            "import subprocess\n"
            "def start():\n"
            "    return subprocess.Popen(['python', 'app.py'], stderr=subprocess.PIPE)\n"
        ),
        "tests/test_ok_devnull.py": (
            "import subprocess\n"
            "def start():\n"
            "    return subprocess.Popen(['python', 'app.py'], stderr=subprocess.DEVNULL)\n"
        ),
        "tests/test_ok_communicate.py": (
            "import subprocess\n"
            "def run_once():\n"
            "    p = subprocess.Popen(['python', '-V'], stderr=subprocess.PIPE)\n"
            "    return p.communicate()\n"
        ),
    }
    index = build_interface_index(files)
    assert "/api/spaces" in index["routes/public.py"]["routes"]
    assert "/api/admin/login" in index["routes/admin.py"]["routes"]
    issues = check_cross_file_contracts(files)
    assert not [i for i in issues if i["code"] == "unmatched_api_route"]
    pipe_issues = [i for i in issues if i["code"] == "popen_pipe_deadlock"]
    assert len(pipe_issues) == 1
    assert pipe_issues[0]["path"] == "tests/test_bad.py"
    assert pipe_issues[0]["severity"] == "error"


def test_python_index_preserves_return_annotations():
    files = {
        "security.py": (
            "from typing import Any\n"
            "def insert_session(conn, user_id: int) -> dict[str, Any]:\n"
            "    return {'session_id': 'x'}\n"
            "def plain(a):\n"
            "    return a\n"
        ),
    }
    index = build_interface_index(files)
    assert index["security.py"]["exports"] == [
        "insert_session(conn, user_id) -> dict[str, Any]",
        "plain(a)",
    ]


def test_detects_swallowed_frontend_field_errors():
    bad_files = {
        "static/api.js": (
            "function describeError(err) {\n"
            "  return err && err.message ? err.message : '请求失败';\n"
            "}\n"
            "function renderFieldErrors(fields) { return fields; }\n"
        ),
        "static/pages.js": (
            "function onFail(err) {\n"
            "  if (err && err.fields) {\n"
            "    show(describeError(err));\n"
            "  }\n"
            "}\n"
        ),
    }
    bad_issues = [i for i in check_cross_file_contracts(bad_files) if i["code"] == "swallowed_field_errors"]
    assert {i["path"] for i in bad_issues} == {"static/api.js", "static/pages.js"}

    good_describe_files = {
        "static/api.js": (
            "function describeError(err) {\n"
            "  var base = err && err.message ? err.message : '请求失败';\n"
            "  if (err && err.fields) {\n"
            "    var details = Object.values(err.fields).join('；');\n"
            "    return details ? base + '：' + details : base;\n"
            "  }\n"
            "  return base;\n"
            "}\n"
        ),
        "static/pages.js": (
            "function onFail(err) {\n"
            "  if (err && err.fields) {\n"
            "    show(describeError(err));\n"
            "  }\n"
            "}\n"
        ),
    }
    assert not [i for i in check_cross_file_contracts(good_describe_files) if i["code"] == "swallowed_field_errors"]

    good_render_files = {
        "static/api.js": (
            "function describeError(err) { return err.message || '请求失败'; }\n"
            "function renderFieldErrors(fields) { return Object.values(fields); }\n"
        ),
        "static/pages.js": (
            "function onFail(err) {\n"
            "  if (err && err.fields) {\n"
            "    renderFieldErrors(err.fields);\n"
            "  }\n"
            "}\n"
        ),
    }
    assert not [i for i in check_cross_file_contracts(good_render_files) if i["code"] == "swallowed_field_errors"]


def test_detects_unbound_page_buttons():
    backend_only = {
        "app_pkg/pages.py": (
            'HTML = \'<button id="publish-btn" type="button">发布</button>\'\n'
        ),
    }
    assert not [i for i in check_cross_file_contracts(backend_only) if i["code"] == "unbound_button_action"]

    files = {
        "app_pkg/pages.py": (
            'HTML = (\n'
            '    \'<button id="publish-btn" type="button">发布</button>\'\n'
            '    \'<button id="reset-activity" type="button">清空</button>\'\n'
            '    \'<button id="roster-print-btn" type="button">打印</button>\'\n'
            '    \'<button id="card-del" type="button" data-action="delete">删除</button>\'\n'
            '    \'<button id="do-print" type="button" onclick="window.print()">打印</button>\'\n'
            '    \'<button id="inline-btn" type="button">内联</button><script>document.getElementById("inline-btn").addEventListener("click", function(){});</script>\'\n'
            ')\n'
        ),
        "static/leader.js": (
            "var els = {};\n"
            "els.publish = byId('publish-btn');\n"
            "els.cancel = byId('cancel-edit');\n"
            "els.publish.disabled = false;\n"
        ),
        "static/roster.js": (
            "var printBtn = document.getElementById('roster-print-btn');\n"
            "printBtn.addEventListener('click', function () { window.print(); });\n"
        ),
    }
    issues = [i for i in check_cross_file_contracts(files) if i["code"] == "unbound_button_action"]
    assert {(i["path"], "publish-btn" in i["issue"], "reset-activity" in i["issue"]) for i in issues} == {
        ("static/leader.js", True, False),
        ("app_pkg/pages.py", False, True),
    }


def test_vislexicon_css_compliance_check():
    # 极简 stub 或 print-only 样式表不误报
    stub_files = {
        "index.html": "<html><body><main>hi</main></body></html>",
        "static/mini.css": "body { margin: 0; color: #333; }\n",
        "static/print.css": "@media print { body { font-size: 12pt; } }\n" + ("/* p */\n" * 40),
    }
    assert not [i for i in check_cross_file_contracts(stub_files) if i["code"] == "vislexicon_css_compliance"]

    # 真实长度但缺少 :root 变量、:focus-visible 和 prefers-reduced-motion 的样式表应告警
    bad_css = (
        "body { margin: 0; font-family: sans-serif; background: #fff; color: #000; }\n"
        ".card { border: 1px solid #ccc; padding: 16px; border-radius: 8px; }\n"
        ".btn { background: blue; color: white; padding: 8px 16px; border: none; }\n"
        ".table { width: 100%; border-collapse: collapse; }\n"
        ".table th, .table td { padding: 8px; border-bottom: 1px solid #eee; text-align: left; }\n"
    )
    bad_files = {
        "index.html": "<html><body><div class='card'>ok</div></body></html>",
        "static/style.css": bad_css,
    }
    issues = [i for i in check_cross_file_contracts(bad_files) if i["code"] == "vislexicon_css_compliance"]
    assert len(issues) == 1
    assert issues[0]["path"] == "static/style.css"
    assert issues[0]["severity"] == "warning"
    assert ":root" in issues[0]["issue"]
    assert ":focus-visible" in issues[0]["issue"]
    assert "prefers-reduced-motion" in issues[0]["issue"]

    # 补齐三项后告警清零
    good_css = (
        ":root { --bg-canvas: #F8FAFC; --bg-surface: #FFFFFF; --text-primary: #0F172A; --accent: #2563EB; }\n"
        + bad_css
        + ":focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }\n"
        + "@media (prefers-reduced-motion: reduce) { * { transition-duration: 0.01ms !important; } }\n"
    )
    good_files = {
        "index.html": "<html><body><div class='card'>ok</div></body></html>",
        "static/style.css": good_css,
    }
    assert not [i for i in check_cross_file_contracts(good_files) if i["code"] == "vislexicon_css_compliance"]


def test_detects_double_wrapped_error_payload():
    bad_files = {
        "app_pkg/validation.py": (
            "class ApiError(Exception):\n"
            "    def to_payload(self):\n"
            "        return {'ok': False, 'error': {'code': '400 BAD_REQUEST', 'message': 'bad'}}\n"
        ),
        "routes/activity_routes.py": (
            "def err_resp(err):\n"
            "    return {'ok': False, 'error': err.to_payload()}\n"
        ),
    }
    issues = [i for i in check_cross_file_contracts(bad_files) if i["code"] == "double_wrapped_error_payload"]
    assert len(issues) == 1
    assert issues[0]["path"] == "routes/activity_routes.py"
    assert issues[0]["severity"] == "error"

    direct_files = {
        "app_pkg/validation.py": bad_files["app_pkg/validation.py"],
        "routes/activity_routes.py": (
            "def err_resp(err):\n"
            "    return err.to_payload()\n"
        ),
    }
    assert not [i for i in check_cross_file_contracts(direct_files) if i["code"] == "double_wrapped_error_payload"]

    inner_files = {
        "app_pkg/validation.py": (
            "class ApiError(Exception):\n"
            "    def to_payload(self):\n"
            "        return {'code': '400 BAD_REQUEST', 'message': 'bad'}\n"
        ),
        "routes/activity_routes.py": bad_files["routes/activity_routes.py"],
    }
    assert not [i for i in check_cross_file_contracts(inner_files) if i["code"] == "double_wrapped_error_payload"]


def test_detects_popen_minimal_env():
    bad_files = {
        "tests/test_var_env.py": (
            "import subprocess, sys\n"
            "def start():\n"
            "    env = {'HOST': '127.0.0.1', 'PORT': '8000', 'DB_PATH': 'a.db'}\n"
            "    return subprocess.Popen([sys.executable, 'app.py'], env=env)\n"
        ),
        "tests/test_inline_env.py": (
            "import subprocess, sys\n"
            "def start():\n"
            "    return subprocess.Popen([sys.executable, 'app.py'], env={'PORT': '8000'})\n"
        ),
        "tests/test_good_copy.py": (
            "import os, subprocess, sys\n"
            "def start():\n"
            "    env = os.environ.copy()\n"
            "    env['PORT'] = '8000'\n"
            "    return subprocess.Popen([sys.executable, 'app.py'], env=env)\n"
        ),
        "tests/test_good_unpack.py": (
            "import os, subprocess, sys\n"
            "def start():\n"
            "    return subprocess.Popen([sys.executable, 'app.py'], env={**os.environ, 'PORT': '8000'})\n"
        ),
        "app_helper.py": (
            "import subprocess, sys\n"
            "def start():\n"
            "    env = {'PORT': '8000'}\n"
            "    return subprocess.Popen([sys.executable, 'app.py'], env=env)\n"
        ),
    }
    issues = [i for i in check_cross_file_contracts(bad_files) if i["code"] == "popen_minimal_env"]
    assert {(i["path"], i["severity"]) for i in issues} == {
        ("tests/test_var_env.py", "error"),
        ("tests/test_inline_env.py", "error"),
    }
