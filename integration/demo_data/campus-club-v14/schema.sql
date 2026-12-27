-- 校园社团活动管理平台 首版数据库结构
-- 适用：SQLite 3（Python 标准库 sqlite3）
-- 说明：本文件由 db.py 的 init_db() 读取并执行；所有语句均为幂等（IF NOT EXISTS / IF EXISTS）。
-- 时间字段统一为 ISO-8601 文本，例如 2026-05-01T09:00:00

PRAGMA foreign_keys = ON;

-- ============================================================
-- 用户账号表
-- role 创建后不可更改，服务端在写操作与名单读取前按角色校验
-- ============================================================
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    password_hash TEXT    NOT NULL,
    role          TEXT    NOT NULL CHECK (role IN ('student', 'club_leader', 'admin')),
    display_name  TEXT    NOT NULL,
    created_at    TEXT    NOT NULL
);

-- username 的唯一约束已自动建立唯一索引，登录查询直接使用；
-- role 仅在汇总与权限校验中作为过滤条件，不单独建索引。

-- ============================================================
-- 服务端会话表
-- session_id 为不可预测随机标识，保存于 HttpOnly Cookie
-- 过期会话在每次请求时按 expires_at 拒绝
-- ============================================================
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT    PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at TEXT    NOT NULL,
    expires_at TEXT    NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions (user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions (expires_at);

-- ============================================================
-- 社团活动表
-- status 首版仅 draft / published 两态，不自动切换
-- published_at 仅发布后写入，草稿为 NULL
-- ============================================================
CREATE TABLE IF NOT EXISTS activities (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id     INTEGER NOT NULL,
    title        TEXT    NOT NULL,
    starts_at    TEXT    NOT NULL,
    location     TEXT    NOT NULL,
    description  TEXT    NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published')),
    created_at   TEXT    NOT NULL,
    updated_at   TEXT    NOT NULL,
    published_at TEXT    NULL,
    FOREIGN KEY (owner_id) REFERENCES users (id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_activities_owner_id ON activities (owner_id);
CREATE INDEX IF NOT EXISTS idx_activities_status ON activities (status);

-- ============================================================
-- 活动报名表
-- UNIQUE(activity_id, student_id) 由数据库兜底拒绝同一学生重复报名
-- 首版报名状态仅 registered，不设取消状态
-- ============================================================
CREATE TABLE IF NOT EXISTS registrations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_id   INTEGER NOT NULL,
    student_id    INTEGER NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'registered' CHECK (status IN ('registered')),
    registered_at TEXT    NOT NULL,
    FOREIGN KEY (activity_id) REFERENCES activities (id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES users (id) ON DELETE CASCADE,
    UNIQUE (activity_id, student_id)
);

CREATE INDEX IF NOT EXISTS idx_registrations_activity_id ON registrations (activity_id);
CREATE INDEX IF NOT EXISTS idx_registrations_student_id ON registrations (student_id);

-- ============================================================
-- 管理员只读活动报名汇总视图
-- 聚合 activities 左连接 registrations 的 COUNT，不提供任何写路径
-- 管理员汇总接口仅查询本视图与活动详情
-- ============================================================
DROP VIEW IF EXISTS activity_read_summary;

CREATE VIEW activity_read_summary AS
SELECT
    a.id           AS id,
    a.title        AS title,
    u.username     AS owner_username,
    a.status       AS status,
    a.starts_at    AS starts_at,
    COUNT(r.id)    AS registration_count
FROM activities AS a
JOIN users AS u ON u.id = a.owner_id
LEFT JOIN registrations AS r ON r.activity_id = a.id
GROUP BY a.id, a.title, u.username, a.status, a.starts_at;
