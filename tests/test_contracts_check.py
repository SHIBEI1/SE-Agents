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
