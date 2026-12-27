"""演示数据初始化脚本：创建学生、负责人、管理员演示账号（密码哈希）与示例活动/报名。

用法：
- 运行 `python3 scripts/seed_demo.py`：初始化数据库结构后写入演示数据（幂等）。
- 演示账号（统一密码 DemoPass123）：
    student_demo / club_leader_demo / admin_demo
- 该脚本仅用于演示或测试环境；默认首次初始化不会自动执行，
  避免正式空库被写入虚构记录。

依赖：db.py（init_db、write_transaction）、security.py（hash_password）。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

# 允许脚本以 `python3 scripts/seed_demo.py` 运行时导入项目根目录模块。
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from db import init_db, write_transaction  # noqa: E402
from security import hash_password  # noqa: E402

DEMO_PASSWORD = "DemoPass123"

DEMO_USERS = (
    {"username": "student_demo", "role": "student", "display_name": "演示学生"},
    {"username": "club_leader_demo", "role": "club_leader", "display_name": "演示负责人"},
    {"username": "admin_demo", "role": "admin", "display_name": "演示管理员"},
)

DEMO_ACTIVITIES = (
    {
        "title": "社团开放日",
        "starts_at_offset_days": 7,
        "location": "图书馆广场",
        "description": "面向全校学生的社团招新与体验活动。",
        "status": "published",
        "registration_usernames": ("student_demo",),
    },
    {
        "title": "编程工作坊（草稿）",
        "starts_at_offset_days": 14,
        "location": "信息楼 302",
        "description": "面向初学者的 Python 入门工作坊，尚在筹备中。",
        "status": "draft",
        "registration_usernames": (),
    },
)

_TS_FORMAT = "%Y-%m-%dT%H:%M:%S"


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _fmt(dt: datetime) -> str:
    return dt.strftime(_TS_FORMAT)


def _ensure_user(conn, username: str, role: str, display_name: str, now_text: str) -> int:
    row = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if row is not None:
        return int(row["id"])
    cursor = conn.execute(
        """INSERT INTO users (username, password_hash, role, display_name, created_at)
           VALUES (?, ?, ?, ?, ?)""",
        (username, hash_password(DEMO_PASSWORD), role, display_name, now_text),
    )
    return int(cursor.lastrowid)


def _ensure_activity(conn, owner_id: int, spec: dict, now: datetime) -> int:
    title = spec["title"]
    row = conn.execute(
        "SELECT id FROM activities WHERE owner_id = ? AND title = ?", (owner_id, title)
    ).fetchone()
    if row is not None:
        return int(row["id"])
    starts_at = _fmt(now + timedelta(days=int(spec["starts_at_offset_days"])))
    now_text = _fmt(now)
    status = spec["status"]
    published_at = now_text if status == "published" else None
    cursor = conn.execute(
        """INSERT INTO activities
               (owner_id, title, starts_at, location, description, status, created_at, updated_at, published_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (owner_id, title, starts_at, spec["location"], spec["description"], status, now_text, now_text, published_at),
    )
    return int(cursor.lastrowid)


def _ensure_registration(conn, activity_id: int, student_id: int, now_text: str) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO registrations (activity_id, student_id, status, registered_at)
           VALUES (?, ?, 'registered', ?)""",
        (activity_id, student_id, now_text),
    )


def seed_demo() -> dict[str, int]:
    """写入演示账号、活动与报名（幂等，可重复执行）。"""
    init_db()
    now = _now()
    now_text = _fmt(now)
    counts = {"users": 0, "activities": 0, "registrations": 0}

    with write_transaction() as conn:
        user_ids: dict[str, int] = {}
        for item in DEMO_USERS:
            uid = _ensure_user(conn, item["username"], item["role"], item["display_name"], now_text)
            user_ids[item["username"]] = uid
            counts["users"] += 1

        leader_id = user_ids["club_leader_demo"]
        for spec in DEMO_ACTIVITIES:
            activity_id = _ensure_activity(conn, leader_id, spec, now)
            counts["activities"] += 1
            for username in spec["registration_usernames"]:
                student_id = user_ids.get(username)
                if student_id is not None:
                    _ensure_registration(conn, activity_id, student_id, now_text)
                    counts["registrations"] += 1

    return counts


def main() -> int:
    counts = seed_demo()
    print(
        "演示数据初始化完成："
        f"用户 {counts['users']}，活动 {counts['activities']}，报名 {counts['registrations']}。"
    )
    print("演示账号（统一密码 DemoPass123）：")
    for item in DEMO_USERS:
        print(f"  - {item['username']} ({item['role']}) / {DEMO_PASSWORD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
