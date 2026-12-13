import http.client
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode


class MarketplaceTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        import socket
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        env = dict(os.environ, HOST="127.0.0.1", PORT=str(self.port), SMTP_HOST="",
                   DB_PATH=str(self.root / "db.sqlite"), ADMIN_PASSWORD="test-admin-password")
        env.pop("PUBLIC_URL", None)
        app = Path(__file__).resolve().parents[1] / "app.py"
        server = subprocess.Popen([sys.executable, str(app)], cwd=tmp, env=env, stderr=subprocess.DEVNULL)
        def stop():
            server.terminate()
            server.wait(timeout=5)
        self.addCleanup(stop)
        for _ in range(60):
            try:
                if self.request("GET", "/")[0] == 200:
                    return
            except OSError:
                time.sleep(.05)
        self.fail("服务未启动")

    def request(self, method, path, form=None, cookie=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            if cookie:
                headers["Cookie"] = cookie
            connection.request(method, path, urlencode(form) if form is not None else None, headers)
            response = connection.getresponse()
            return response.status, response.read().decode(), response.getheader("Set-Cookie")
        finally:
            connection.close()

    def register(self, email):
        form = {"email": email, "password": "Example.123", "phone": "13812341234"}
        self.assertEqual(self.request("POST", "/register", form)[0], 302)
        self.assertEqual(self.request("POST", "/login", form)[0], 401)
        return form

    def activate(self, form):
        log = (self.root / "maillog.txt").read_text()
        token = re.findall(r"/activate\?token=(\w+)", log)[-1]
        self.assertEqual(len(token), 64)
        self.assertIn(f":{self.port}/activate", log)
        self.assertEqual(self.request("GET", "/activate?token=" + token)[0], 200)
        self.assertEqual(self.request("GET", "/activate?token=" + token)[0], 400)
        return self.request("POST", "/login", form)[2].split(";")[0]

    def test_fallback_and_activation(self):
        self.assertIn("邮箱验证暂不可用", self.request("GET", "/")[1])
        self.activate(self.register("person@example.invalid"))

    def test_admin_requires_password_and_activates_once(self):
        form = self.register("person@example.invalid")
        self.assertEqual(self.request("POST", "/admin/activate", {"email": form["email"]})[0], 403)
        data = {"email": form["email"], "password": "test-admin-password"}
        self.assertEqual(self.request("POST", "/admin/activate", data)[0], 200)
        self.assertEqual(self.request("POST", "/admin/activate", data)[0], 404)
        self.assertEqual(self.request("POST", "/login", form)[0], 302)

    def test_marketplace_lifecycle(self):
        seller = self.activate(self.register("seller@example.invalid"))
        buyer = self.activate(self.register("buyer@example.invalid"))
        fields = {"title": "二手书", "desc": "九成新", "price": "12.50"}
        self.assertEqual(self.request("POST", "/item/new", fields)[0], 302)
        self.assertNotIn("二手书", self.request("GET", "/")[1])
        self.assertEqual(self.request("POST", "/item/new", fields, seller)[0], 302)
        self.assertIn("二手书", self.request("GET", "/")[1])
        details = self.request("GET", "/item/1")[1]
        self.assertIn("138****1234", details)
        self.assertNotIn("13812341234", details)
        self.assertEqual(self.request("POST", "/message", {"item_id": 1, "text": "可以自取吗？"})[0], 302)
        with sqlite3.connect(self.root / "db.sqlite") as conn:
            self.assertEqual(conn.execute("SELECT sender_id FROM messages").fetchone(), (None,))
        self.assertIn("可以自取吗？", self.request("GET", "/my_items", cookie=seller)[1])
        self.assertEqual(self.request("POST", "/item/1/mark_sold", {}, buyer)[0], 403)
        self.assertEqual(self.request("POST", "/item/1/mark_sold", {}, seller)[0], 302)
        self.assertIn("已售", self.request("GET", "/item/1")[1])
        self.assertNotIn("二手书", self.request("GET", "/")[1])
