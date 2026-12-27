-- schema.sql
-- 校园社团活动管理平台 首版数据库结构
-- 表：users / sessions / activities / registrations
-- 视图：activity_read_summary（管理员只读汇总）
-- 说明：仅使用 SQLite 标准 DDL，由 db.init_db() 在连接上执行。

-- ---------------------------------------------------------------------------
-- M1 本地账号
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    password_hash TEXT    NOT NULL,
    role          TEXT    NOT NULL CHECK (role IN ('student', 'club_leader', 'admin')),
    display_name  TEXT    NOT NULL,
    created_at    TEXT    NOT NULL
);

-- username 的 UNIQUE 约束已自动建立唯一索引，用于登录查询与注册判重。

-- ---------------------------------------------------------------------------
-- M1 服务端会话
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT    PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    created_at TEXT    NOT NULL,
    expires_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions (user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions (expires_at);

-- ---------------------------------------------------------------------------
-- M2 社团活动
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS activities (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id     INTEGER NOT NULL REFERENCES users (id),
    title        TEXT    NOT NULL,
    starts_at    TEXT    NOT NULL,
    location     TEXT    NOT NULL,
    description  TEXT    NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published')),
    created_at   TEXT    NOT NULL,
    updated_at   TEXT    NOT NULL,
    published_at TEXT    NULL
);

CREATE INDEX IF NOT EXISTS idx_activities_owner_id ON activities (owner_id);
CREATE INDEX IF NOT EXISTS idx_activities_status ON activities (status);

-- ---------------------------------------------------------------------------
-- M3 活动报名
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS registrations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_id   INTEGER NOT NULL REFERENCES activities (id) ON DELETE CASCADE,
    student_id    INTEGER NOT NULL REFERENCES users (id),
    status        TEXT    NOT NULL DEFAULT 'registered' CHECK (status IN ('registered')),
    registered_at TEXT    NOT NULL,
    CONSTRAINT uq_registration_activity_student UNIQUE (activity_id, student_id)
);

CREATE INDEX IF NOT EXISTS idx_registrations_activity_id ON registrations (activity_id);
CREATE INDEX IF NOT EXISTS idx_registrations_student_id ON registrations (student_id);

-- ---------------------------------------------------------------------------
-- M4 管理员只读活动报名汇总视图
-- 聚合 activities 左连接 registrations 的 COUNT；不提供任何写路径。
-- 输出列：id、title、owner_username、owner_display_name、status、starts_at、
--         registration_count、created_at、updated_at、published_at
-- ---------------------------------------------------------------------------
DROP VIEW IF EXISTS activity_read_summary;

CREATE VIEW activity_read_summary AS
SELECT
    a.id                                      AS id,
    a.title                                   AS title,
    a.owner_id                                AS owner_id,
    u.username                                AS owner_username,
    u.display_name                            AS owner_display_name,
    a.status                                  AS status,
    a.starts_at                               AS starts_at,
    a.location                                AS location,
    a.created_at                              AS created_at,
    a.updated_at                              AS updated_at,
    a.published_at                            AS published_at,
    COALESCE(COUNT(r.id), 0)                  AS registration_count
FROM activities AS a
JOIN users AS u ON u.id = a.owner_id
LEFT JOIN registrations AS r ON r.activity_id = a.id AND r.status = 'registered'
GROUP BY a.id, a.title, a.owner_id, u.username, u.display_name, a.status,
         a.starts_at, a.location, a.created_at, a.updated_at, a.published_at;
