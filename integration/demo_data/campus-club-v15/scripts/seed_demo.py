"""演示数据初始化脚本：创建学生、社团负责人、管理员演示账号及示例活动。

用法：
    python3 scripts/seed_demo.py            # 幂等写入演示数据
    python3 scripts/seed_demo.py --reset    # 先删除既有演示数据再写入

密码以 PBKDF2-HMAC 随机盐哈希保存在 users.password_hash，不写入明文。
脚本仅用于本地演示与测试，不会在正式空库首次启动时由服务自动执行。
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

# 允许直接以 `python3 scripts/seed_demo.py` 运行：把项目根目录加入导入路径
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import db  # noqa: E402
import security  # noqa: E402


# ---------------------------------------------------------------------------
# 演示数据定义
# ---------------------------------------------------------------------------

DEFAULT_STUDENT_PASSWORD = "student123"
DEFAULT_LEADER_PASSWORD = "leader123"
DEFAULT_ADMIN_PASSWORD = "admin123"

DEMO_USERS: list[dict[str, str]] = [
    {
        "username": "student_demo",
        "password": DEFAULT_STUDENT_PASSWORD,
        "role": "student",
        "display_name": "王同学",
    },
    {
        "username": "student_demo2",
        "password": DEFAULT_STUDENT_PASSWORD,
        "role": "student",
        "display_name": "李同学",
    },
    {
        "username": "leader_demo",
        "password": DEFAULT_LEADER_PASSWORD,
        "role": "club_leader",
        "display_name": "李负责人",
    },
    {
        "username": "leader_demo2",
        "password": DEFAULT_LEADER_PASSWORD,
        "role": "club_leader",
        "display_name": "赵负责人",
    },
    {
        "username": "admin",
        "password": os.environ.get("ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD,
        "role": "admin",
        "display_name": "系统管理员",
    },
]

DEMO_ACTIVITIES: list[dict[str, Any]] = [
    {
        "owner_username": "leader_demo",
        "title": "社团招新开放日",
        "starts_at_offset_days": 7,
        "starts_at_hour": 9,
        "location": "体育馆",
        "description": "面向全校学生的社团招新活动，现场展示各社团特色并接受报名咨询。",
        "status": "published",
    },
    {
        "owner_username": "leader_demo",
        "title": "摄影社周末外拍",
        "starts_at_offset_days": 14,
        "starts_at_hour": 14,
        "location": "东区湖畔",
        "description": "摄影社组织周末外拍，提供基础器材体验与拍摄指导。（草稿，尚未发布）",
        "status": "draft",
    },
    {
        "owner_username": "leader_demo2",
        "title": "辩论队友谊赛",
        "starts_at_offset_days": 10,
        "starts_at_hour": 19,
        "location": "教学楼 A201",
        "description": "校辩论队与兄弟院校辩论队的友谊交流赛，欢迎同学到场观赛。",
        "status": "published",
    },
]

# 演示报名：学生账号 -> 活动标题
DEMO_REGISTRATIONS: list[tuple[str, str]] = [
    ("student_demo", "社团招新开放日"),
    ("student_demo2", "社团招新开放日"),
    ("student_demo", "辩论队友谊赛"),
]


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _compute_starts_at(offset_days: int, hour: int) -> str:
    target = (datetime.now() + timedelta(days=offset_days)).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )
    return target.isoformat()


def _find_user(username: str, db_path: Optional[str]) -> Optional[dict[str, Any]]:
    row = db.query_one(
        "SELECT id, username, role, display_name FROM users WHERE username = ?",
        (username,),
        db_path,
    )
    return db.row_to_dict(row)


def _find_activity(owner_id: int, title: str, db_path: Optional[str]) -> Optional[dict[str, Any]]:
    row = db.query_one(
        "SELECT id, owner_id, title, status FROM activities WHERE owner_id = ? AND title = ?",
        (owner_id, title),
        db_path,
    )
    return db.row_to_dict(row)


# ---------------------------------------------------------------------------
# 写入逻辑
# ---------------------------------------------------------------------------

def seed_users(db_path: Optional[str]) -> dict[str, dict[str, Any]]:
    """创建演示账号（已存在则跳过），返回 username -> user 记录。

    已存在的管理员账号会校验其密码哈希是否与当前 ADMIN_PASSWORD 一致；
    不一致时重新写入哈希，保证验收环境与库内哈希保持一致。
    """
    result: dict[str, dict[str, Any]] = {}
    created_at = _now_iso()
    for spec in DEMO_USERS:
        username = spec["username"]
        existing = _find_user(username, db_path)
        if existing:
            if spec["role"] == "admin":
                row = db.query_one(
                    "SELECT password_hash FROM users WHERE username = ?",
                    (username,),
                    db_path,
                )
                stored_hash = row["password_hash"] if row else ""
                if not security.verify_password(spec["password"], stored_hash):
                    new_hash = security.hash_password(spec["password"])
                    db.execute(
                        "UPDATE users SET password_hash = ? WHERE username = ?",
                        (new_hash, username),
                        db_path,
                    )
                    print(f"[update] 管理员密码哈希已与 ADMIN_PASSWORD 同步：{username}")
                else:
                    print(f"[skip] 账号已存在且密码一致：{username}（角色 {existing['role']}）")
            else:
                print(f"[skip] 账号已存在：{username}（角色 {existing['role']}）")
            result[username] = existing
            continue
        password_hash = security.hash_password(spec["password"])
        user_id = db.execute(
            """
            INSERT INTO users (username, password_hash, role, display_name, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (username, password_hash, spec["role"], spec["display_name"], created_at),
            db_path,
        )
        print(f"[create] 账号：{username}（角色 {spec['role']}，密码 {spec['password']}）")
        result[username] = {
            "id": user_id,
            "username": username,
            "role": spec["role"],
            "display_name": spec["display_name"],
        }
    return result


def seed_activities(
    users: dict[str, dict[str, Any]], db_path: Optional[str]
) -> dict[str, dict[str, Any]]:
    """创建示例活动（已存在则跳过），返回 title -> activity 记录。"""
    result: dict[str, dict[str, Any]] = {}
    for spec in DEMO_ACTIVITIES:
        owner = users.get(spec["owner_username"])
        if owner is None:
            print(f"[warn] 缺少负责人 {spec['owner_username']}，跳过活动：{spec['title']}")
            continue
        existing = _find_activity(int(owner["id"]), spec["title"], db_path)
        if existing:
            result[spec["title"]] = existing
            print(f"[skip] 活动已存在：《{spec['title']}》（状态 {existing['status']}）")
            continue
        now = _now_iso()
        starts_at = _compute_starts_at(spec["starts_at_offset_days"], spec["starts_at_hour"])
        published_at = now if spec["status"] == "published" else None
        activity_id = db.execute(
            """
            INSERT INTO activities
                (owner_id, title, starts_at, location, description, status,
                 created_at, updated_at, published_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(owner["id"]),
                spec["title"],
                starts_at,
                spec["location"],
                spec["description"],
                spec["status"],
                now,
                now,
                published_at,
            ),
            db_path,
        )
        print(f"[create] 活动：《{spec['title']}》（状态 {spec['status']}，开始 {starts_at}）")
        result[spec["title"]] = {
            "id": activity_id,
            "owner_id": int(owner["id"]),
            "title": spec["title"],
            "status": spec["status"],
        }
    return result


def seed_registrations(
    users: dict[str, dict[str, Any]],
    activities: dict[str, dict[str, Any]],
    db_path: Optional[str],
) -> int:
    """创建演示报名（已存在或被唯一约束拦下则跳过），返回新增行数。"""
    created = 0
    for username, title in DEMO_REGISTRATIONS:
        student = users.get(username)
        activity = activities.get(title)
        if student is None or activity is None:
            print(f"[warn] 跳过报名：{username} -> 《{title}》（缺少账号或活动）")
            continue
        if activity.get("status") != "published":
            print(f"[warn] 跳过报名：{username} -> 《{title}》（活动未发布）")
            continue
        existing = db.query_one(
            "SELECT id FROM registrations WHERE activity_id = ? AND student_id = ?",
            (int(activity["id"]), int(student["id"])),
            db_path,
        )
        if existing:
            print(f"[skip] 报名已存在：{username} -> 《{title}》")
            continue
        try:
            db.execute(
                """
                INSERT INTO registrations (activity_id, student_id, status, registered_at)
                VALUES (?, ?, 'registered', ?)
                """,
                (int(activity["id"]), int(student["id"]), _now_iso()),
                db_path,
            )
            created += 1
            print(f"[create] 报名：{username} -> 《{title}》")
        except Exception as exc:  # 唯一约束冲突等，保持幂等
            print(f"[skip] 报名写入被跳过：{username} -> 《{title}》（{exc}）")
    return created


def reset_demo_data(db_path: Optional[str]) -> None:
    """删除本脚本创建的演示数据（仅限演示账号及其活动、报名）。"""
    usernames = [spec["username"] for spec in DEMO_USERS]
    placeholders = ",".join("?" for _ in usernames)
    rows = db.query_all(
        f"SELECT id FROM users WHERE username IN ({placeholders})",
        tuple(usernames),
        db_path,
    )
    user_ids = [int(r["id"]) for r in rows]
    if not user_ids:
        print("[reset] 未发现演示账号，无需清理")
        return
    with db.write_transaction(db_path) as conn:
        for uid in user_ids:
            conn.execute(
                "DELETE FROM registrations WHERE student_id = ? OR activity_id IN "
                "(SELECT id FROM activities WHERE owner_id = ?)",
                (uid, uid),
            )
            conn.execute("DELETE FROM activities WHERE owner_id = ?", (uid,))
        id_placeholders = ",".join("?" for _ in user_ids)
        conn.execute(
            f"DELETE FROM sessions WHERE user_id IN ({id_placeholders})", tuple(user_ids)
        )
        conn.execute(
            f"DELETE FROM users WHERE id IN ({id_placeholders})", tuple(user_ids)
        )
    print(f"[reset] 已清理 {len(user_ids)} 个演示账号及其活动与报名")


def seed_demo(db_path: Optional[str] = None, reset: bool = False) -> dict[str, Any]:
    """写入全部演示数据，返回统计摘要。"""
    db.ensure_initialized(db_path)
    if reset:
        reset_demo_data(db_path)
    users = seed_users(db_path)
    activities = seed_activities(users, db_path)
    registrations_created = seed_registrations(users, activities, db_path)
    registry_counts = db.query_all(
        """
        SELECT a.id, a.title, a.status, COUNT(r.id) AS registration_count
        FROM activities a LEFT JOIN registrations r ON r.activity_id = a.id
        GROUP BY a.id ORDER BY a.id
        """,
        (),
        db_path,
    )
    print("\n===== 演示数据摘要 =====")
    print(f"演示账号：{len(users)} 个")
    print(f"示例活动：{len(activities)} 个")
    print(f"本次新增报名：{registrations_created} 条")
    for row in registry_counts:
        print(f"  - 《{row['title']}》 状态={row['status']} 报名人数={row['registration_count']}")
    print("\n演示账号与密码：")
    for spec in DEMO_USERS:
        print(f"  {spec['username']} / {spec['password']}  角色={spec['role']}")
    print("\n说明：密码以 PBKDF2 哈希存储，本输出仅为本地演示方便。")
    return {
        "users": len(users),
        "activities": len(activities),
        "registrations_created": registrations_created,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="写入本地演示数据（幂等）")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="写入前先清理本脚本创建的演示账号及其活动与报名",
    )
    parser.add_argument(
        "--db-path",
        default=None,
        help="数据库路径；默认读取 DB_PATH 环境变量，否则使用项目目录下 app.db",
    )
    args = parser.parse_args(argv)
    try:
        seed_demo(db_path=args.db_path, reset=args.reset)
    except db.SchemaError as exc:
        print(f"[error] 数据库初始化失败：{exc}", file=sys.stderr)
        return 1
    except db.BusyError as exc:
        print(f"[error] 数据库繁忙，请稍后重试：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
