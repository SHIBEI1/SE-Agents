"""Offline campus sample. All space records are synthetic."""

FILES = {
    "app.py": '''import json
import os
import sqlite3
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

SPACES = [
    dict(id="A", building="东楼", status="开放", source="校方（模拟）", updated="09:00"),
    dict(id="B", building="东楼", status="关闭", source="校方（模拟）", updated="09:00"),
    dict(id="C", building="西楼", status="开放", source="校方（模拟）", updated="09:00"),
]


def search(building="", status=""):
    return [r for r in SPACES if (not building or r["building"] == building)
            and (not status or r["status"] == status)]


def feedback(space=None, text=None):
    with sqlite3.connect(os.getenv("DB_PATH", "campus.sqlite")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS feedback(space TEXT, body TEXT)")
        if space is not None:
            if space not in {s["id"] for s in SPACES} or not text or not text.strip():
                raise ValueError("无效纠错")
            db.execute("INSERT INTO feedback VALUES (?,?)", (space, text.strip()))
        return [dict(space=s, text=t) for s, t in db.execute(
            "SELECT space,body FROM feedback ORDER BY rowid DESC")]


class Handler(BaseHTTPRequestHandler):
    def reply(self, value, status=200):
        html = isinstance(value, str)
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.end_headers()
        self.wfile.write((value if html else json.dumps(value)).encode())

    def do_GET(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        rows = search(query.get("building", [""])[0], query.get("status", [""])[0])
        if url.path == "/api/spaces":
            return self.reply(dict(items=rows, count=len(rows)))
        if url.path == "/api/feedback":
            return self.reply(dict(items=feedback()))
        if url.path != "/":
            return self.send_error(404)
        cards = "".join("<li>" + " · ".join(r.values()) + "</li>" for r in rows)
        notes = "".join("<li>" + escape(r["space"] + " " + r["text"]) + "</li>" for r in feedback())
        self.reply(f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>校园自习空间</title><style>main{{max-width:48em;margin:5vh auto;font:18px/2 system-ui}}
select,button,input{{padding:.6em}}button{{background:#186453;color:white}}</style></head>
<body><main><h1>校园自习空间</h1><p>教学样例 · 非实际开放信息</p>
<form><select name="building"><option value="">全部楼栋</option><option>东楼</option><option>西楼</option></select>
<select name="status"><option value="">全部状态</option><option>开放</option><option>关闭</option></select>
<button>筛选</button></form><ul>{cards}</ul><h2>纠错记录</h2>
<form method="post" action="/feedback"><select name="space"><option>A</option><option>B</option>
<option>C</option></select><input name="text" required><button>提交纠错</button></form>
<ul>{notes}</ul></main></body></html>""")

    def do_POST(self):
        if self.path != "/feedback":
            return self.send_error(404)
        values = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        try:
            feedback(values["space"][0], values["text"][0])
        except (KeyError, ValueError):
            return self.send_error(400)
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()


if __name__ == "__main__":
    HTTPServer((os.getenv("HOST", "127.0.0.1"), int(os.getenv("PORT", "8080"))), Handler).serve_forever()
''',
    "tests/test_app.py": '''import unittest
from unittest.mock import patch
from app import feedback, search


class CampusTest(unittest.TestCase):
    def test_filter(self):
        self.assertEqual([r["id"] for r in search("东楼", "开放")], ["A"])
        self.assertEqual(search("西楼", "关闭"), [])

    def test_source(self):
        self.assertEqual(search()[0]["updated"], "09:00")
        self.assertIn("校方", search()[0]["source"])

    @patch.dict("os.environ", DB_PATH=":memory:")
    def test_feedback(self):
        self.assertEqual(feedback("A", "B"), [{"space": "A", "text": "B"}])
        with self.assertRaises(ValueError):
            feedback("X", "B")
''',
    "README.md": """# 自习空间查询（离线模拟数据）
<!-- project-startup -->
打开 http://127.0.0.1:8080/ ，筛选楼栋和开放状态，可按空间编号提交纠错。
默认数据库为 campus.sqlite。运行 python -m unittest discover -s tests。""",
}


def fixture(task, payload):
    if task == "project_probe":
        return {"questions": []}
    if task == "project_file":
        return {"content": FILES[payload["当前文件"]["path"]]}
    if task == "project_review":
        return {"findings": []}
    if task != "project_plan":
        raise ValueError(f"未配置离线响应 {task}")
    checks = [
        dict(label="主页", path="/", html="校园自习空间"),
        dict(label="筛选空间", path="/api/spaces?building=%E4%B8%9C%E6%A5%BC&status=%E5%BC%80%E6%94%BE",
             fields={"count": 1, "items.0.id": "A", "items.0.updated": "09:00", "items.0.source": "校方（模拟）"}),
        dict(label="纠错", method="POST", path="/feedback", form={"space": "A", "text": "B"}, status=303),
        dict(label="读取纠错", path="/api/feedback", fields={"items.0.space": "A", "items.0.text": "B"}),
    ]
    return {"contracts": "查询 /api/spaces，提交 /feedback，读取 /api/feedback",
            "files": [dict(path=p, purpose=purpose, dependencies=[] if p == "app.py" else ["app.py"])
                      for p, purpose in zip(FILES, ["筛选空间及持久化纠错", "业务测试", "启动说明"], strict=True)],
            "acceptance": dict(runtime="python", surface="web", entry="app.py",
                               tests=["tests/test_app.py"], checks=checks)}
