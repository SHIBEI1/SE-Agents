import hmac
import html
import math
import os
import secrets
import sqlite3
import time
from email.parser import BytesParser
from email.policy import default
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import db
import smtp

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))
ROOT = Path(__file__).resolve().parent
UPLOADS = Path(db.DB_PATH).resolve().parent / "uploads"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
sessions = {}
smtp_available = False


def esc(value):
    return html.escape(str(value), quote=True)


def password_hash(password, salt):
    import hashlib
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1).hex()


class RequestHandler(BaseHTTPRequestHandler):
    def send(self, status, body="", location=None, cookie=None, content_type="text/html; charset=utf-8"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if location:
            self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def page(self, title, content):
        self.send(200, '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                  '<meta name="viewport" content="width=device-width"><link rel="stylesheet" href="/static/css/main.css">'
                  f'<title>{esc(title)}</title><body><header><nav><a href="/">首页</a> · '
                  '<a href="/register">注册</a> · <a href="/login">登录</a> · '
                  '<a href="/item/new">发布商品</a> · <a href="/my_items">我的商品</a></nav></header>'
                  f'<main><h1>{esc(title)}</h1>{content}</main></body></html>')

    def user(self):
        cookies = SimpleCookie(self.headers.get("Cookie", ""))
        cookie = cookies.get("session_id")
        if cookie and (session := sessions.get(cookie.value)):
            if session[1] > time.monotonic():
                return session[0]
            sessions.pop(cookie.value, None)
        return None

    def form(self):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 <= size <= 5 * 1024 * 1024 + 16384:
            raise ValueError("提交内容过大")
        body = self.rfile.read(size)
        content_type = self.headers.get("Content-Type", "")
        if not content_type.startswith("multipart/form-data"):
            return {key: vals[0] for key, vals in parse_qs(body.decode()).items()}, None
        message = BytesParser(policy=default).parsebytes(
            b"Content-Type: " + content_type.encode("ascii") + b"\r\n\r\n" + body)
        fields, image = {}, None
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if name == "image" and part.get_filename():
                image = part.get_payload(decode=True)
            elif name and not part.get_filename():
                fields[name] = part.get_payload(decode=True).decode()
        return fields, image

    def do_GET(self):
        route = urlsplit(self.path)
        path = route.path
        if path == "/":
            listings = "".join(
                f'<li><a href="/item/{row["id"]}">{esc(row["title"])}</a> · ¥{row["price"]:.2f}</li>'
                for row in db.fetch_all("SELECT * FROM items WHERE status='listed' ORDER BY id DESC")
            )
            alert = ('' if smtp_available else '<p class="smtp-alert">邮箱验证暂不可用，请联系管理员 '
                     '<a href="/admin/activate">手动激活</a></p>')
            self.page("二手交易平台", f"{alert}<ul>{listings}</ul>")
        elif path in {"/register", "/login"}:
            register = path == "/register"
            phone = '<label>联系电话（选填）<input name="phone" type="tel"></label>' if register else ""
            self.page("注册" if register else "登录", '<form method="post">'
                      '<label>邮箱<input name="email" type="email" required></label>'
                      '<label>密码<input name="password" type="password" minlength="8" required></label>'
                      f'{phone}<button>提交</button></form>')
        elif path == "/activate":
            token = parse_qs(route.query).get("token", [""])[0]
            with db.get_db_connection() as conn, conn:
                changed = conn.execute(
                    "UPDATE users SET is_active=1, activation_token=NULL WHERE activation_token=? AND is_active=0",
                    (token,),
                ).rowcount
            self.send(200 if changed else 400, "激活成功，可以登录" if changed else "激活链接无效")
        elif path == "/admin/activate":
            self.page("管理员激活", '<form method="post"><label>用户邮箱<input name="email" type="email" required>'
                      '</label><label>管理员密码<input name="password" type="password" required></label>'
                      '<button>激活</button></form>')
        elif path in {"/item/new", "/my_items"}:
            user = self.user()
            if not user:
                return self.send(302, location="/login")
            if path == "/item/new":
                return self.page("发布商品", '<form method="post" enctype="multipart/form-data">'
                                 '<label>标题<input name="title" required></label>'
                                 '<label>价格<input name="price" type="number" min="0" step=".01" required></label>'
                                 '<label>说明<textarea name="desc" required></textarea></label>'
                                 '<label>图片<input type="file" name="image" accept="image/jpeg,image/png"></label>'
                                 '<button>发布</button></form>')
            parts = []
            for row in db.fetch_all("SELECT * FROM items WHERE seller_id=? ORDER BY id DESC", (user,)):
                parts.append(f'<section><a href="/item/{row["id"]}">{esc(row["title"])}</a>'
                             f'<form method="post" action="/item/{row["id"]}/mark_sold"><button>标为已售</button></form>')
                for msg in db.fetch_all("SELECT text FROM messages WHERE item_id=? ORDER BY id DESC", (row["id"],)):
                    parts.append(f'<p>{esc(msg["text"])}</p>')
                parts.append("</section>")
            self.page("我的商品", "".join(parts))
        elif path.startswith("/item/") and path[6:].isdigit():
            item = db.fetch_one("SELECT i.*, u.phone FROM items i JOIN users u ON i.seller_id=u.id WHERE i.id=?",
                                (path[6:],))
            if not item:
                return self.send(404, "商品不存在")
            phone = item["phone"]
            masked = phone[:3] + "****" + phone[-4:] if len(phone) == 11 else ""
            image = f'<img src="/uploads/{esc(item["image_path"])}" alt="商品图片">' if item["image_path"] else ""
            status = "已售" if item["status"] == "sold" else "在售"
            self.page(item["title"], f'{image}<p>¥{item["price"]:.2f} · {status}</p>'
                      f'<p>{esc(item["desc"])}</p><p>{esc(masked)}</p><form method="post" action="/message">'
                      f'<input type="hidden" name="item_id" value="{item["id"]}">'
                      '<label>留言<textarea name="text" required></textarea></label><button>发送</button></form>')
        elif path in {"/static/css/main.css", "/static/js/main.js"}:
            file = ROOT / path.lstrip("/")
            self.send(200, file.read_bytes(), content_type="text/css" if file.suffix == ".css" else "text/javascript")
        elif path.startswith("/uploads/"):
            name = path.split("/")[-1]
            stem, _, suffix = name.partition(".")
            if len(stem) != 32 or not all(c in "0123456789abcdef" for c in stem) or suffix not in {"png", "jpg"}:
                return self.send(404)
            picture = UPLOADS / name
            if not picture.is_file():
                return self.send(404)
            self.send(200, picture.read_bytes(), content_type="image/jpeg" if suffix == "jpg" else "image/png")
        else:
            self.send(404, "页面不存在")

    def do_POST(self):
        try:
            fields, image = self.form()
            self.submit(urlsplit(self.path).path, fields, image)
        except ValueError as error:
            self.send(400, esc(error))

    def submit(self, path, fields, image):
        user = self.user()
        email = fields.get("email", "").strip().lower()
        password = fields.get("password", "")
        if path == "/register":
            phone = fields.get("phone", "").strip()
            if "@" not in email or not 8 <= len(password) <= 128 or len(email) > 254:
                raise ValueError("邮箱或密码格式无效")
            salt = secrets.token_bytes(16)
            token = secrets.token_hex(32)
            try:
                db.execute("INSERT INTO users(email,password_hash,phone,activation_token) VALUES(?,?,?,?)",
                           (email, salt.hex() + ":" + password_hash(password, salt), phone, token))
            except sqlite3.IntegrityError:
                return self.send(409, "邮箱已注册")
            smtp.send_activation_email(email, token)
            return self.send(302, location="/login")
        if path == "/login":
            row = db.fetch_one("SELECT * FROM users WHERE email=?", (email,))
            if row and row["is_active"] and ":" in row["password_hash"] and len(password) <= 128:
                salt, hashed = row["password_hash"].split(":", 1)
                if hmac.compare_digest(password_hash(password, bytes.fromhex(salt)), hashed):
                    sid = secrets.token_urlsafe(32)
                    sessions[sid] = (row["id"], time.monotonic() + 3600)
                    return self.send(302, location="/", cookie=f"session_id={sid}; Path=/; HttpOnly; SameSite=Lax; Max-Age=3600")
            return self.send(401, "登录失败，请核对账号、密码和激活状态")
        if path == "/admin/activate":
            if not ADMIN_PASSWORD or not hmac.compare_digest(password.encode(), ADMIN_PASSWORD.encode()):
                return self.send(403, "管理员凭据无效")
            with db.get_db_connection() as conn, conn:
                changed = conn.execute(
                    "UPDATE users SET is_active=1, activation_token=NULL WHERE email=? AND is_active=0",
                    (email,),
                ).rowcount
            return self.send(200 if changed else 404, "激活成功" if changed else "找不到待激活账号")
        if path == "/item/new":
            if not user:
                return self.send(302, location="/login")
            title, desc = fields.get("title", "").strip(), fields.get("desc", "").strip()
            price = float(fields.get("price", ""))
            if not title or not desc or not math.isfinite(price) or price < 0:
                raise ValueError("商品信息无效")
            filename = None
            if image:
                suffix = "png" if image.startswith(b"\x89PNG\r\n\x1a\n") else "jpg" if image.startswith(b"\xff\xd8\xff") else None
                if not suffix or len(image) > 5 * 1024 * 1024:
                    raise ValueError("仅支持 5 MB 以内的 JPEG 或 PNG")
                filename = f"{secrets.token_hex(16)}.{suffix}"
                UPLOADS.mkdir(exist_ok=True)
                (UPLOADS / filename).write_bytes(image)
            db.execute("INSERT INTO items(seller_id,title,price,desc,image_path) VALUES(?,?,?,?,?)",
                       (user, title, price, desc, filename))
            return self.send(302, location="/my_items")
        if path == "/message":
            item_id, text = fields.get("item_id", ""), fields.get("text", "").strip()
            if not item_id.isdigit() or not text or len(text) > 2000:
                raise ValueError("留言内容无效")
            if not db.fetch_one("SELECT id FROM items WHERE id=?", (item_id,)):
                return self.send(404, "商品不存在")
            db.execute("INSERT INTO messages(item_id,sender_id,text,timestamp) VALUES(?,?,?,strftime('%Y-%m-%dT%H:%M:%SZ','now'))",
                       (item_id, user, text))
            return self.send(302, location=f"/item/{item_id}")
        route = path.split("/")
        if len(route) == 4 and route[1] == "item" and route[2].isdigit() and route[3] == "mark_sold":
            with db.get_db_connection() as conn, conn:
                changed = conn.execute("UPDATE items SET status='sold' WHERE id=? AND seller_id=?",
                                       (route[2], user)).rowcount
            return self.send(302, location=f"/item/{route[2]}") if changed else self.send(403, "只有卖家可以操作")
        self.send(404, "页面不存在")


if __name__ == "__main__":
    db.init_db()
    smtp_available = smtp.test_smtp_connect()
    with ThreadingHTTPServer((HOST, PORT), RequestHandler) as server:
        server.serve_forever()
