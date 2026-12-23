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
