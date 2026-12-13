# 我想简单做一个类似闲鱼这样的二手交易平台，不需要很复杂具… · 软件开发技术报告

待复核草案 · 生成模型 `qwen-plus`

## 用户原始想法

我想简单做一个类似闲鱼这样的二手交易平台，不需要很复杂具备基本功能即可

## 用户对关键问题的答复

围绕「我想简单做一个类似闲鱼这样的二手交易平台，不需要很复杂具备基本功能即可」先做能体验核心用户流程的最小版本。推迟次要功能，未明确的范围和限制留作待确认项。

## 目标、角色与版本范围

业务问题：个人用户缺乏轻量、零依赖、易部署的二手闲置流转工具，现有平台（闲鱼等）功能过重、依赖外部服务、部署门槛高，无法满足社区中心、课程原型、离线场景等简易协作需求。

角色与权限边界：
- 卖家：注册/登录后可发布商品（R02）、查看自己商品及关联留言（R04）、标记已售（R05）；
- 买家：未登录即可浏览列表与详情页（R03）、提交留言（R04）；
- 运营者：无独立账号体系，通过开放 /admin/activate 路径（R06/R07）执行手动激活，无其他管理权限（如删商品、封用户）；
- 系统：自动维护 users.is_active、items.status、messages.timestamp，不提供实时通知、审核流、举报处理等进阶能力。

首版范围（MVP）：
- 必须实现：邮箱注册+token激活（R01）、商品CRUD+图片上传（R02）、未登录浏览+脱敏手机号展示（R03）、站内留言持久化与卖家聚合查看（R04）、商品状态两态切换（R05）、后台手动激活接口（R06）、SMTP失效降级提示（R07）；
- 技术栈锁定：Python 标准库（http.server 或轻量 Flask 封装、smtplib、sqlite3、os）、SQLite 存储全量数据（users/items/messages）、图片存 ./uploads/、前端纯 HTML/CSS/JS（Flexbox 响应式）；
- 部署约束：单机本地运行，2周内可完成开发、测试、文档交付；

后续范围（非首版）：
- 不包含：即时聊天、AI估价、LBS推荐、多平台登录、第三方支付、物流轨迹、内容feeds流、用户评价体系、图片压缩、邮件模板定制、多图上传、分类筛选、搜索关键词高亮；
- 待确认项：举报机制、用户头像、消息已读标记、商品编辑/下架、密码找回（首版仅支持重注册）。

可衡量目标（AC-001）：
- 两个真实用户（A/B）在不同浏览器（Chrome/Firefox/Safari）中，完成以下端到端闭环：
  ① A 注册邮箱 a@example.com → 激活（SMTP 成功或 /admin/activate 手动）→ 登录 → 发布商品 X；
  ② B 访问首页 → 浏览列表 → 点击 X 进入详情页 → 提交留言；
  ③ A 登录 → 进入‘我的商品’ → 查看 X 的留言 → 点击‘标记已售’；
- 全程无崩溃/白屏/404；所有数据（users/items/messages/uploads）在服务重启后完整保留；
- 验证方式：人工执行 + sqlite3 命令行检查记录 + 文件系统 ls ./uploads/ 确认图片存在。

## 关键流程与业务规则

主流程（发布-浏览-留言-标记已售）：
1. 卖家注册并激活账户（R01）→ 登录 → 进入发布页（R02）→ 填写标题/价格/描述、上传≤5MB JPG/PNG图片 → 提交后跳转至商品详情页；
2. 买家未登录即可访问首页（R03）→ 浏览商品列表 → 点击任一商品进入详情页 → 查看脱敏手机号（138****1234）并填写站内留言表单 → 提交后页面显示‘留言已发送’（R04）；
3. 卖家登录 → 进入‘我的商品’页 → 查看所发布商品及按时间倒序排列的买家留言 → 点击‘标记已售’按钮 → 页面刷新并显示‘已售’标签，数据库 items.status 更新为 'sold'（R05）。

异常路径（SMTP 失效）：
- 启动服务时检测 smtplib.SMTP 连通性失败（SMTP_HOST 为空/无效/超时）→ 首页渲染时插入 DOM 文本‘邮箱验证暂不可用，请联系管理员’并附带指向 /admin/activate 的超链接（R07）；
- 运营者访问 /admin/activate → 输入待激活邮箱（如 test@example.com）→ 点击‘激活’→ 后端校验 CSRF token 后执行 UPDATE users SET is_active = 1 WHERE email = ? → 返回成功提示，用户可立即登录（R06）；
- 若运营者无技术能力，支持离线命令行兜底：sqlite3 db.sqlite 'UPDATE users SET is_active = 1 WHERE email = "test@example.com"' → 重启服务后该用户可正常登录发布（OBJ-005 验证要求）。

状态定义：
- users.is_active ∈ {0, 1}，默认 0（未激活），激活后为 1；
- items.status ∈ {'listed', 'sold'}，默认 'listed'；
- messages 表无状态字段，仅记录 sender_id/item_id/text/timestamp；
进入条件：
- 发布需登录且 is_active = 1；
- 留言无需登录（R04 明确‘买家可在商品详情页提交’，未限定登录态）；
- 标记已售需卖家登录且为该商品 owner；
操作者：
- 卖家（发布者）、买家（留言者）、运营者（手动激活者）；
失败与补偿：
- SMTP 失败不阻断注册（R01 接受 file:// 模式写日志），首页显式提示 + /admin/activate 兜底（R07）；
- 图片上传扩展名非法或含路径遍历字符（如 ../etc/passwd）→ 前端 JS 阻止提交 + 后端 os.path.basename() 强制截断 + 白名单校验 → 返回 400 错误页并提示‘仅支持 JPG/PNG 格式’；
- 留言表单空内容提交 → 后端拒绝插入，返回 400 并提示‘留言不能为空’。

## 默认设计决策与待验证假设

- **SMTP 配置能力与兜底路径**。建议采用 采用 SMTP_HOST 环境变量控制：若为空/无效/超时则自动降级为 file:// 模式（写 ./maillog.txt），首页强制显示‘邮箱验证暂不可用’提示并链接至 /admin/activate；/admin/activate 页面默认开放、无权限校验、含 CSRF token 防护。依据是 用户明确‘简单’‘基本功能即可’（HC-01），SMTP 非核心交易链路，但邮箱验证是最低成本身份锚点（PF-001）。强制要求用户配置 Gmail App Password 或 Postfix 违反‘普通终端用户无运维经验’现实（OBJ-003/OBJ-005）。file:// 模式 + /admin/activate 是唯一兼顾可验证性（AC-001）、零外部依赖（SO-001）与开发期兜底的方案。验证方式为 本地启动服务，设置 SMTP_HOST='' → 访问首页确认提示文本与链接存在 → 提交注册 → 检查 ./maillog.txt 是否含有效 /activate?token=xxx → 手动访问该链接确认账户激活 → 或改用 /admin/activate 激活同一邮箱 → 验证登录发布全流程。备选方案为 完全移除邮箱验证，改为注册即激活（is_active=1）。但将导致机器人批量注册风险，违反 CLM-001 ‘基础可追溯性’诉求，且与用户接受‘邮箱验证保障基础可追溯性’隐含前提冲突。

- **留言无需登录态**。建议采用 R04 明确‘买家可在商品详情页提交站内留言’，不强制要求登录。后端仅校验 item_id 存在、text 非空、timestamp 为当前 UTC 时间，不校验 sender_id 是否为有效用户（允许匿名留言）。依据是 用户未限定留言必须登录（输入中无相关约束），且‘简单’定位要求最小交互摩擦。强制登录会增加买家使用门槛，破坏‘浏览→留言’最短链路（PG-001）。数据库 messages.sender_id 可为空或设为 0（匿名），不影响卖家查看聚合留言（R04 验收标准未要求 sender_id 关联用户信息）。验证方式为 未登录状态下访问任意商品详情页 → 填写留言提交 → 检查 messages 表新增记录，sender_id 字段值为 NULL 或 0，item_id/text/timestamp 符合预期 → 卖家登录后‘我的商品’页仍能正确显示该留言。备选方案为 要求买家必须注册登录后才能留言。但将导致买家需先注册再浏览再留言，链路变长，且与 R03 ‘未登录可浏览详情页’形成逻辑割裂，增加首版复杂度（需额外登录态管理），违反 NG-001 ‘不实现非必要功能’原则。

- **图片存储路径与文件名安全**。建议采用 后端接收上传文件后，调用 os.path.basename() 提取原始文件名，仅保留合法字符（字母/数字/下划线/连字符），强制转换为小写，校验扩展名是否在 ['jpg','jpeg','png'] 白名单内（忽略大小写），生成唯一前缀（如 time.time_ns() % 1000000）拼接，保存为 ./uploads/{prefix}.{ext}，数据库 items.image_path 存相对路径。依据是 输入明确要求‘图片上传单图 ≤ 5MB，前端通过 accept 属性与 JS size 校验，后端不做重复校验’，但未豁免路径遍历与扩展名伪造风险。os.path.basename() 是 Python 标准库最简路径净化方式，白名单校验可防恶意文件执行，唯一前缀避免重名覆盖。相对路径存储符合 SQLite 轻量定位，且 ./uploads/ 目录由应用创建，无需额外权限。验证方式为 上传文件名为 '../../../etc/passwd' → 后端提取 basename 后为 'passwd' → 扩展名校验失败 → 返回 400；上传 'TEST.JPEG' → 提取为 'test.jpeg' → 白名单匹配 → 保存为 ./uploads/123456.jpeg → 数据库存储 'uploads/123456.jpeg' → 重启服务后文件与路径仍可被详情页 img src 加载。备选方案为 直接信任前端 accept 和 JS 校验，后端不做任何文件名/扩展名校验。但将导致路径遍历（如 ../.htaccess）或执行文件（.php）上传风险，违反基本安全实践，且与‘所有代码须可用 Python 标准库实现’约束中隐含的可靠性要求冲突。

## 详细需求与验收标准

- **R01 · 必须 · 新用户**。通过邮箱+密码注册，注册后账户 is_active = 0；系统生成唯一 token 激活链接，通过 SMTP 或 file:// 模式送达；用户点击链接后 is_active 更新为 1。
  - 验收标准：① 注册提交后，数据库 users 表中对应记录 is_active = 0；② 若 SMTP_HOST != 'file://'，smtplib 成功发送含有效 /activate?token=xxx 链接的 HTML 邮件；③ 若 SMTP_HOST == 'file://'，./maillog.txt 中生成含可点击 token 的完整邮件内容；④ 手动访问该链接后，users.is_active 更新为 1。

- **R02 · 必须 · 已登录卖家**。发布二手商品，填写标题、价格、描述，上传单张 JPG/PNG 图片（≤5MB）；图片经 os.path.basename() 提取并白名单校验后，保存至 ./uploads/，相对路径存入 SQLite。
  - 验收标准：① 前端 input accept='image/jpeg,image/png' 且 JS 校验 file.size ≤ 5242880；② 后端调用 os.path.basename() 提取原始文件名，拒绝含 '/'、'..' 或非 .jpg/.jpeg/.png（忽略大小写）的文件；③ 上传成功后，./uploads/ 下存在合法命名文件，items 表中 image_path 值为相对路径（如 uploads/abc123.jpg）；④ 重启服务后该文件与数据库记录仍存在。

- **R03 · 必须 · 未登录买家**。浏览商品列表及详情页；详情页中手机号显示为 4 位星号掩码（如 138****1234），原始号码仅存于数据库，前端 DOM 不泄露明文。
  - 验收标准：① 任意商品详情页中，手机号显示为 4 位星号掩码格式（如 138****1234）；② 查看页面源码或 DevTools Elements 面板，确认 DOM 中无完整手机号明文；③ 数据库 users 表中 phone 字段存储完整号码（如 13812341234）。

- **R04 · 必须 · 买家**。在商品详情页提交站内留言，留言内容（item_id, text, timestamp）持久化至 SQLite messages 表；卖家登录后可在‘我的商品’页查看按时间倒序排列的留言。
  - 验收标准：① 提交留言后，messages 表新增记录，字段非空且 timestamp 为当前 UTC 时间；② 卖家登录后，‘我的商品’页列出其发布的所有商品，并为每件商品显示关联留言（按 timestamp DESC 排序）；③ 重启服务后 messages 表数据完整保留。

- **R05 · 必须 · 卖家**。在‘我的商品’页将商品状态由‘上架’切换为‘已售’，状态变更实时更新数据库 items.status 字段，UI 清晰标识当前状态。
  - 验收标准：① 点击‘标记已售’按钮后，items.status 从 'listed' 更新为 'sold'；② 页面立即刷新显示‘已售’标签（非 JavaScript 临时样式）；③ 列表页中该商品条目同步显示‘已售’状态；④ 重启服务后状态值不变。

- **R06 · 必须 · 运营者**。访问 /admin/activate 页面，输入未激活邮箱并提交，后端校验 CSRF token 后执行 users.is_active = 1 更新，无需登录态或额外权限校验。
  - 验收标准：① 访问 /admin/activate 显示含 email 输入框与‘激活’按钮的表单；② 表单包含隐藏 CSRF token 字段且提交时校验通过；③ 输入未激活邮箱（如 test@example.com）并提交，users.is_active 更新为 1；④ 无登录态或权限控制，开发期默认开放。

- **R07 · 建议 · 所有访客**。当 SMTP 连通性检测失败时，首页显示清晰提示‘邮箱验证暂不可用，请联系管理员’，并提供指向 /admin/activate 的显眼链接。
  - 验收标准：① 启动服务前设置 SMTP_HOST='' 或无效地址；② 启动后访问首页，DOM 中存在文本‘邮箱验证暂不可用，请联系管理员’；③ 该文本旁有超链接指向 /admin/activate，点击可跳转。

## 系统架构与技术选型

### 部署边界与运行模型
系统为**单机轻量 Web 应用**，部署边界严格限定在用户本地终端（Windows/macOS/Linux）：
- **无服务端依赖**：不依赖云主机、容器平台或 PaaS；
- **零外部网络调用**（除 SMTP 可选外）：所有业务逻辑、数据存储、静态资源均在 `./` 目录下完成；
- **进程模型**：单 Python 进程启动 HTTP 服务（含内置 SQLite 文件锁保护），支持 `Ctrl+C` 安全退出，重启后状态自动恢复。

### 模块划分与职责
| 模块 | 职责 | 关键实现 | 数据契约 |
|------|------|-----------|------------|
| `auth/` | 注册、登录、激活、会话管理 | `sqlite3` 查询 users 表；`secrets.token_urlsafe()` 生成 token；`http.cookies` 管理 session_id | `users(email, password_hash, is_active, created_at)` |
| `item/` | 商品发布、状态更新、列表/详情渲染 | `os.path.basename()` + 扩展名白名单校验；`time.time_ns()` 生成唯一文件前缀 | `items(id, seller_id, title, price, desc, image_path, status, created_at)` |
| `message/` | 匿名留言提交、按 item_id 聚合查询 | 允许 `sender_id IS NULL`；`timestamp` 强制 `datetime('now')` | `messages(id, item_id, sender_id, text, timestamp)` |
| `admin/` | `/admin/activate` 手动激活入口 | 无权限校验；CSRF token 由 `secrets.token_hex(16)` 生成并存于内存（非 DB） | — |
| `mail/` | 邮箱验证链路调度 | `smtplib.SMTP().connect()` 尝试连接；失败则写入 `./maillog.txt`（UTF-8 格式） | — |

### 技术栈选型与取舍
```mermaid
graph LR
A[HTTP Server] --> B[Python stdlib http.server]
A --> C[Flask 2.3.x minimal]
B -.->|✅ 零依赖、纯标准库、调试友好| D[首选]
C -->|⚠️ 需 pip install，违反 SO-001 “零外部依赖”| E[弃用]
F[DB] --> G[SQLite3]
F --> H[PostgreSQL]
G -.->|✅ 内置、单文件、ACID、无需运维| I[首选]
H -->|❌ 需独立安装/配置，违背 OBJ-003/OBJ-005| J[排除]
K[Image Store] --> L[./uploads/ + relative path]
K --> M[Cloud Storage API]
L -.->|✅ 本地文件系统直读、无 SDK、重启不丢失| N[首选]
M -->|❌ 强制网络依赖与密钥配置，违反 SO-001| O[排除]
```

**核心取舍说明**：
- **Web 框架**：选用 `http.server` 子类封装（非 Flask/FastAPI），因首版仅需 7 个路由（`/`, `/register`, `/login`, `/item/new`, `/item/<id>`, `/message`, `/admin/activate`），`http.server` 可在 <200 行内完成路由分发、表单解析、JSON 响应及重定向，避免引入任何第三方包；
- **数据库驱动**：直接使用 `sqlite3` 模块，`PRAGMA journal_mode=WAL` 启用 WAL 模式提升并发读写安全，满足 R04/R05 的多用户异步操作需求；
- **会话管理**：基于 `http.cookies` + 内存字典（`{session_id: user_id}`）实现，超时清理交由客户端 `Max-Age=3600` 控制，符合“简单”定位（NG-001），且规避了 Redis 等外部依赖；
- **图片路径存储**：`items.image_path` 存相对路径（如 `uploads/abc123.jpg`），前端 `<img src="{{ image_path }}">` 直接引用，无需代理或额外路由，降低实现复杂度。

### 首版可构建性保障
- 所有模块均可在 Python 3.11+ 标准库下独立验证；
- `./db.sqlite` 和 `./uploads/` 目录由应用首次启动时自动创建；
- SMTP 失效路径已通过 `file://` 降级与 `/admin/activate` 双兜底覆盖（R01/R06/R07），不构成阻断风险；
- 无前端构建步骤：HTML/CSS/JS 全部内联或静态引用，`index.html` 可双击浏览器打开（只读模式），服务启动后支持完整交互。

## 数据模型与状态流转

### 数据表结构定义

| 表名 | 字段 | 类型 | 约束/说明 |
|------|------|------|-----------|
| `users` | `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | 自增主键 |
| | `email` | `TEXT NOT NULL UNIQUE` | 唯一索引，注册凭证 |
| | `password_hash` | `TEXT NOT NULL` | `hashlib.scrypt()` 生成（salt 长度32，n=2¹⁴） |
| | `is_active` | `INTEGER NOT NULL DEFAULT 0 CHECK(is_active IN (0,1))` | R01/R06 核心状态字段 |
| | `created_at` | `TEXT NOT NULL DEFAULT (datetime('now'))` | ISO8601 UTC 格式（如 `2024-05-20T14:23:17Z`） |
| `items` | `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | 自增主键 |
| | `seller_id` | `INTEGER NOT NULL` | 外键 → `users.id`（无 ON DELETE CASCADE，避免误删用户导致商品丢失） |
| | `title` | `TEXT NOT NULL` | ≤100 字符 |
| | `price` | `REAL NOT NULL CHECK(price >= 0)` | 支持小数（如 `9.9`） |
| | `desc` | `TEXT NOT NULL` | ≤1000 字符 |
| | `image_path` | `TEXT` | 相对路径（如 `uploads/789abc.jpg`），允许为 NULL（R02 允许无图发布） |
| | `status` | `TEXT NOT NULL DEFAULT 'listed' CHECK(status IN ('listed','sold'))` | R05 状态字段 |
| | `created_at` | `TEXT NOT NULL DEFAULT (datetime('now'))` | UTC 时间戳 |
| `messages` | `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | 自增主键 |
| | `item_id` | `INTEGER NOT NULL` | 外键 → `items.id`（无级联，保留留言历史） |
| | `sender_id` | `INTEGER` | 允许 NULL（R04 匿名留言），不强制关联 `users.id` |
| | `text` | `TEXT NOT NULL` | ≤500 字符 |
| | `timestamp` | `TEXT NOT NULL DEFAULT (datetime('now'))` | UTC 时间戳，R04 要求严格一致 |

**关键索引**：
- `CREATE INDEX idx_items_seller_status ON items(seller_id, status);` —— 加速卖家‘我的商品’页按状态过滤（R05）
- `CREATE INDEX idx_messages_item_time ON messages(item_id, timestamp DESC);` —— 加速 R04 留言聚合查询（按时间倒序）
- `CREATE INDEX idx_users_email ON users(email);` —— 加速登录/激活时 email 查找（已由 UNIQUE 隐含）

### 核心状态转换与事务边界

#### 1. 用户激活状态（`users.is_active`）
- **初始值**：`INSERT INTO users (...) VALUES (...)` → `is_active = 0`（R01①）
- **激活路径**：
  - ✅ SMTP 成功：`UPDATE users SET is_active = 1 WHERE email = ? AND token = ?`（原子更新，token 单次有效）
  - ✅ `/admin/activate`：`UPDATE users SET is_active = 1 WHERE email = ?`（无 token 校验，R06③）
- **事务边界**：单条 `UPDATE`，无跨表依赖；失败则回滚至 `is_active = 0`，无副作用。

#### 2. 商品状态（`items.status`）
- **初始值**：`INSERT INTO items (...) VALUES (...)` → `status = 'listed'`（R05 默认）
- **变更路径**：`UPDATE items SET status = 'sold' WHERE id = ? AND seller_id = ?`（需校验操作者身份，防越权）
- **事务边界**：单条 `UPDATE`，不涉及留言或用户表；重启后状态持久化（R05④）。

#### 3. 留言生命周期（`messages`）
- **创建**：`INSERT INTO messages(item_id, sender_id, text, timestamp) VALUES (?, ?, ?, datetime('now'))`（R04①）
- **不可变性**：无 `UPDATE` / `DELETE` 接口（首版不支持编辑/撤回），符合 R04③“重启后数据完整保留”要求。

### 历史快照与数据完整性保障
- **无显式快照表**：首版不实现版本历史（如 `items_history`），因 R05 仅两态切换、R04 留言不可编辑，状态变更本身即为最小粒度事件。
- **外键约束**：SQLite 启用 `PRAGMA foreign_keys = ON`，确保 `items.seller_id` 和 `messages.item_id` 指向真实记录（插入时校验，删除用户/商品时不级联）。
- **时间一致性**：所有 `datetime('now')` 使用 SQLite 内置函数，避免 Python `time.time()` 与数据库时区偏差，满足 R04①/R05④的 UTC 时间要求。

## 接口与集成契约

### 核心 HTTP 接口定义

| 路径 | 方法 | 角色 | 请求字段（`application/x-www-form-urlencoded` 或 `multipart/form-data`） | 响应（`text/html` 或 `application/json`） | 错误码 | 幂等性 |
|------|------|------|-----------------------------------|-----------------------------------|--------|---------|
| `/register` | `POST` | 新用户 | `email`（非空字符串）、`password`（≥8 字符） | `302 → /login?msg=registered`；失败时 `200` 渲染含错误提示的注册页 | `400`（邮箱重复、密码过短）、`500`（DB 写入失败） | ✅ `email` 唯一约束保障重复提交仅创建 1 条 `is_active=0` 记录 |
| `/activate?token=xxx` | `GET` | 新用户 | URL 参数 `token`（64 字符 URL-safe base64） | `302 → /login?msg=activated`；失败返回 `404` 或 `400`（token 无效/已用） | `400`（签名失效、过期 >24h）、`404`（无匹配 email） | ✅ token 单次有效，二次访问返回 `404` |
| `/admin/activate` | `POST` | 运营者 | `email`（文本框）、隐藏字段 `csrf_token`（16 字节 hex） | `200` 渲染成功页（含“已激活”文本）；校验失败返回 `403` | `403`（CSRF token 不匹配）、`400`（email 格式非法） | ✅ 多次提交同一邮箱，`UPDATE` 无副作用（`is_active` 已为 1） |
| `/item/new` | `POST` | 已登录卖家 | `title`, `price`, `desc`, `image`（file） | `302 → /item/{id}`；图片校验失败返回 `400`（含提示） | `400`（字段空、price<0、扩展名非法、路径遍历字符）、`401`（未登录或 `is_active=0`） | ✅ 文件名经 `os.path.basename()` 截断 + 白名单后生成唯一前缀，重复上传同名文件产生不同路径 |
| `/message` | `POST` | 买家（可未登录） | `item_id`（整数）、`text`（非空 ≤500 字符） | `302 → /item/{item_id}?msg=message_sent`；空内容返回 `400` | `400`（`item_id` 不存在、`text` 空）、`401`（仅当强制登录策略变更时启用，当前不触发） | ✅ `INSERT` 无业务级幂等要求；重复提交生成多条独立留言（符合 R04 设计） |
| `/item/{id}/mark_sold` | `POST` | 卖家（需登录且为 owner） | 无 body，依赖 session 中 `user_id` 与路径中 `id` 校验 | `302 → /my_items`；成功后 `items.status='sold'` 持久化 | `401`（未登录）、`403`（seller_id ≠ session.user_id）、`404`（item_id 不存在） | ✅ `UPDATE ... WHERE id=? AND seller_id=?` 多次执行结果一致 |
| `/`（首页） | `GET` | 所有访客 | 无 | `200`；若 SMTP 检测失败，DOM 中注入 `<div class="smtp-alert">邮箱验证暂不可用，请联系管理员 <a href="/admin/activate">手动激活</a></div>` | — | ✅ 静态响应，无副作用 |

### 关键集成契约说明

- **SMTP 集成**：
  - 后端不封装完整邮件服务，仅通过 `smtplib.SMTP(host, port)` 尝试 `connect()` + `ehlo()`；超时（`socket.timeout`）或 `ConnectionRefusedError` 触发降级；
  - 降级逻辑：`SMTP_HOST` 为空/无效时，跳过发送，写入 `./maillog.txt`（UTF-8），格式为 `[ISO8601] EMAIL: {email}\nTOKEN_URL: http://localhost:8000/activate?token={token}\n---\n`；
  - 契约承诺：**不依赖任何 SMTP 认证机制（如 OAuth2、App Password）**，仅支持明文账号密码（若需）或纯连接测试。

- **图片存储集成**：
  - 前端 `input[type=file]` 的 `accept="image/jpeg,image/png"` 仅为辅助校验；后端以 `os.path.basename(file.filename)` 强制提取文件名，拒绝含 `/` 或 `..` 的原始名；
  - 扩展名校验使用 `pathlib.Path(filename).suffix.lower() in ['.jpg','.jpeg','.png']`，忽略大小写；
  - 存储路径生成：`f"uploads/{int(time.time_ns() % 1000000):06d}.{ext}"`，确保单机内高概率唯一（R02③要求）。

### 请求与响应示例：匿名留言提交

**请求**：
```http
POST /message HTTP/1.1
Host: localhost:8000
Content-Type: application/x-www-form-urlencoded

item_id=123&text=请问还能议价吗%EF%BC%9F
```

**响应**：
```http
HTTP/1.1 302 Found
Location: /item/123?msg=message_sent

[空响应体]
```

**数据库效果**（`messages` 表新增）：
| id | item_id | sender_id | text | timestamp |
|----|---------|-----------|------|-----------|
| 456 | 123 | NULL | 请问还能议价吗？ | 2024-05-20T14:23:17Z |

> ✅ 符合 R04：`sender_id` 允许 NULL；`timestamp` 由 SQLite `datetime('now')` 生成；重启后记录仍存在。

## 安全、并发与故障处理

### 权限校验与数据保护

- **垂直权限控制**：
  - 所有需登录的端点（`/item/new`, `/my_items`, `/item/{id}/mark_sold`）在请求处理前校验 `session_id` 是否存在于内存会话字典，且对应 `user_id` 的 `users.is_active = 1`；未通过返回 `401` 并重定向至 `/login?msg=auth_required`。
  - `/item/{id}/mark_sold` 额外执行 `SELECT seller_id FROM items WHERE id = ?`，严格比对 `seller_id == session.user_id`，防越权操作（`403` 响应）。
  - `/admin/activate` **不校验登录态或角色**（R06④），但强制校验 CSRF token：服务启动时生成全局 `admin_csrf_secret`（`secrets.token_hex(16)`），渲染表单时嵌入 `hidden` 字段，提交时比对 `hmac.digest(admin_csrf_secret, email.encode(), 'sha256')[:16].hex()`，失败返回 `403`。

- **水平权限隔离**：
  - `messages` 表中 `sender_id` 允许为 `NULL`（匿名留言），查询时 **不关联 `users` 表**；卖家查看留言仅 `SELECT * FROM messages WHERE item_id IN (SELECT id FROM items WHERE seller_id = ?) ORDER BY timestamp DESC`，杜绝跨商品数据泄露。
  - 商品详情页手机号脱敏由 **后端模板渲染完成**：`{{ phone[:3] + '****' + phone[-4:] if phone else '' }}`，确保 DOM 中无明文（R03②），数据库 `users.phone` 始终存完整号码（R03③）。

### 并发控制与重复写入防护

- **SQLite WAL 模式保障读写安全**：
  - 启动时执行 `PRAGMA journal_mode=WAL`，允许多个读事务与单个写事务并发，避免 `database is locked`；所有 `INSERT`/`UPDATE` 使用参数化查询，防止 SQL 注入。

- **幂等性设计（防重复提交）**：
  | 接口 | 机制 | 说明 |
  |------|------|------|
  | `/register` | `email UNIQUE` 约束 + `is_active=0` 默认值 | 重复提交相同邮箱 → `sqlite3.IntegrityError` → 返回 `400` 提示“邮箱已注册”，不创建新记录 |
  | `/activate?token=xxx` | `token` 单次有效 + `WHERE email = ? AND token = ?` 更新条件 | 激活成功后 `token` 不删除，但 `UPDATE` 语句中 `AND token = ?` 使二次请求匹配 0 行 → `rowcount == 0` → 返回 `404` |
  | `/item/{id}/mark_sold` | `UPDATE ... WHERE id = ? AND seller_id = ?` | 即使前端重复点击，多次执行结果一致（`status` 保持 `'sold'`） |
  | `/message` | **无业务级幂等要求**（R04③允许多条留言） | 重复提交生成独立记录，符合“留言即事实”设计，非缺陷 |

### 超时、重试与故障恢复

- **SMTP 连通性检测**：
  - 启动时尝试 `smtplib.SMTP(SMTP_HOST, SMTP_PORT or 587).connect(timeout=5)`；超时/拒绝则设 `smtp_available = False`，首页注入提示（R07）。
  - **不重试**：SMTP 是可选通道，降级路径（`file://` 日志 + `/admin/activate`）已完备，重试无业务价值且增加复杂度。

- **文件上传故障恢复**：
  - 图片保存前检查 `./uploads/` 目录存在（`os.makedirs('./uploads', exist_ok=True)`）；若磁盘满，`OSError` 捕获后返回 `500` 并记录错误日志（`print(f'[ERROR] Upload failed: {e}')`）。
  - 数据库 `INSERT INTO items` 与文件系统 `open(..., 'wb')` **不同事务**：先写 DB（含 `image_path` NULL），再保存文件；若文件写入失败，`UPDATE items SET image_path = ? WHERE id = ?` 补全路径，确保状态最终一致。

- **服务重启韧性**：
  - 所有状态（`users.is_active`, `items.status`, `messages.timestamp`）均持久化至 `db.sqlite`，重启后自动加载；
  - 会话字典内存存储，重启丢失 → 用户需重新登录，符合首版“简单”定位（NG-001），无需 Redis 等外部状态服务。

## 工程组织与部署

建议采用扁平化单目录结构：./app.py（主服务）、./db.sqlite（SQLite 数据库）、./uploads/（图片存储）、./maillog.txt（SMTP 降级日志）、./templates/（HTML 模板）、./static/（CSS/JS）。环境配置通过 .env 文件管理 SMTP_HOST、SMTP_PORT、SECRET_KEY，使用 python-dotenv 加载（若需 pip install，可退化为 os.environ.get() + 默认空值）。部署拓扑即单机本地进程：python app.py 启动 HTTP 服务（默认端口 8000），无反向代理或容器封装。数据库迁移由 app.py 首次启动时自动执行：检查 db.sqlite 是否存在 → 若否，执行 CREATE TABLE 语句建表并设置 PRAGMA journal_mode=WAL；若已存在，跳过建表，仅校验关键索引（缺失则创建）。日志监控仅需标准输出：所有错误 print('[ERROR] ...')，激活成功 print('[INFO] User activated: ...')，便于 tail -f nohup.out 跟踪。备份恢复极简：定期 cp db.sqlite db.sqlite.$(date +%Y%m%d)；回滚即 cp db.sqlite.YYYYMMDD db.sqlite 并重启服务。操作顺序：① 创建空目录；② 复制 app.py / templates / static；③ 运行 python app.py；④ 浏览器访问 http://localhost:8000 验证首页；⑤ 执行 sqlite3 db.sqlite '.tables' 确认三张表存在；⑥ 检查 ./uploads/ 自动创建。全程无需 sudo、Docker 或数据库管理员权限。

## 开发阶段与交付验收

按依赖闭环拆分为四阶段：① 基础框架（2人日）：完成 app.py 路由分发骨架、SQLite 初始化、/ 和 /register GET/POST 实现，交付物为可注册但未激活的用户记录（users.is_active=0），完成条件：sqlite3 db.sqlite 'SELECT email,is_active FROM users' 返回新记录且 is_active=0；② 激活与登录（3人日）：实现 /activate?token=xxx、/login、session 管理、SMTP 连通性检测及 file:// 降级，交付物为完整注册→激活→登录→跳转流程，完成条件：SMTP_HOST='' 时注册后 maillog.txt 含有效 token，且 /admin/activate 可手动激活；③ 商品与留言（4人日）：实现 /item/new 图片上传安全校验、/item/{id} 脱敏渲染、/message 匿名提交、/my_items 聚合查询，交付物为买家未登录留言+卖家查看闭环，完成条件：messages.sender_id 为 NULL 且 /my_items 显示该留言；④ 状态与验收（2人日）：实现 /item/{id}/mark_sold、首页 SMTP 提示注入、全链路重启验证，交付物为端到端 MVP 包（含 README.md、一键启动脚本 run.sh），完成条件：两个真实用户在 Chrome/Firefox 中完成 AC-001 全流程，且 sqlite3 db.sqlite 'PRAGMA integrity_check' 返回 'ok'。总估算 11 人日，缓冲 1 人日应对环境差异。

## 风险、待核查事项与替代方案

最高风险：SMTP_HOST 配置有效性无法静态验证（如防火墙拦截 587 端口但 connect() 不超时）。验证动作：启动时执行 smtplib.SMTP(host, port, timeout=5).connect()，捕获 socket.timeout / ConnectionRefusedError；启用条件：SMTP_HOST 非空字符串；负责人：开发者；失败替代：自动降级至 file:// 模式并首页提示（R07 已覆盖，不阻断）。中风险：SQLite WAL 模式在某些旧版 Python（<3.11）下 journal_mode=WAL 返回 'delete'。验证动作：启动后执行 PRAGMA journal_mode，检查返回值是否为 'wal'；启用条件：首次启动初始化 DB 时；负责人：开发者；失败替代：接受 DELETE 模式（仍满足 R04/R05 并发读写基本需求，仅降低高并发写入吞吐，首版非瓶颈）。低风险：买家匿名留言导致 seller_id 关联缺失，影响未来扩展。验证动作：检查 messages 表查询是否始终独立于 users 表（SELECT * FROM messages WHERE item_id = ?）；启用条件：R04 开发完成；负责人：测试者；失败替代：当前设计即合规（R04 明确允许 sender_id=NULL），无需修改。所有风险均无阻断项，因兜底路径已嵌入架构（file://、DELETE 模式、NULL sender_id）。

## 需求与测试追踪

- **测试 01 · R01**。新用户注册后账户初始状态为 is_active = 0，且 SMTP 可用时成功发送含有效激活链接的邮件
  - 操作：1. 启动服务前确保 SMTP_HOST 和 SMTP_PORT 配置有效；2. 发送 POST /register 请求，body 包含合法 email 和 password；3. 检查数据库 users 表对应记录；4. 检查 SMTP 连接日志及实际邮件内容（或 maillog.txt）
  - 预期：users.is_active == 0；SMTP connect 成功；邮件正文包含格式为 http://localhost:8000/activate?token=xxx 的可点击链接，token 为 64 字符 URL-safe base64

- **测试 02 · R01**。新用户通过 file:// 模式注册，激活信息写入 maillog.txt
  - 操作：1. 设置 SMTP_HOST='file://'；2. 执行 /register；3. 检查 ./maillog.txt 是否存在且 UTF-8 编码；4. 验证文件末尾包含 [ISO8601] EMAIL: ...\nTOKEN_URL: http://localhost:8000/activate?token=xxx
  - 预期：./maillog.txt 存在且最后一段含完整 EMAIL 和 TOKEN_URL 行，token 与数据库中 users.token 字段值一致（若存储），且为 64 字符 URL-safe base64

- **测试 03 · R01**。用户点击激活链接后，is_active 正确更新为 1，且 token 不可重用
  - 操作：1. 从 maillog.txt 或邮件中提取 token；2. 发送 GET /activate?token=xxx；3. 再次用同一 token 发起请求；4. 查询数据库 users 表对应 email 记录
  - 预期：首次请求返回 302 → /login?msg=activated；users.is_active == 1；二次请求返回 404；数据库中 token 字段未被清空但 WHERE email=? AND token=? 不再匹配任何行

- **测试 04 · R02**。卖家上传合法 JPG 图片，文件保存成功且 image_path 正确写入数据库
  - 操作：1. 登录有效 seller 账户；2. POST /item/new，multipart/form-data 中含 title, price, desc 和合法 .jpg 文件（≤5MB，不含路径遍历字符）；3. 检查 ./uploads/ 目录；4. 查询 items 表最新记录
  - 预期：HTTP 响应 302 → /item/{id}；./uploads/{timestamp_prefix}.jpg 存在且可打开；items.image_path 值为 uploads/{timestamp_prefix}.jpg；重启服务后该路径仍存在且数据库字段未变

- **测试 05 · R02**。卖家尝试上传含路径遍历或非法扩展名的图片，应被拒绝
  - 操作：1. 构造 filename='../../etc/passwd' 的 multipart 文件字段；2. 构造 filename='test.php'；3. 分别提交 /item/new；4. 观察响应与 uploads 目录
  - 预期：两次请求均返回 400；响应体含错误提示（如 '文件名不合法' 或 '不支持的图片格式'）；./uploads/ 下无新增文件；items 表无新增记录

- **测试 06 · R03**。未登录买家访问商品详情页，手机号在 DOM 中脱敏显示且无明文泄露
  - 操作：1. 创建一条 seller_id 关联的 users 记录，phone='13812341234'；2. 创建对应 items 记录；3. 以未登录状态 GET /item/{id}；4. 查看响应 HTML 源码及 DevTools Elements 面板
  - 预期：页面中手机号显示为 '138****1234'；源码和 Elements 面板中无 '13812341234' 明文；数据库 users.phone 值仍为完整号码

- **测试 07 · R04**。买家提交留言后，messages 表正确插入记录，timestamp 为 UTC 时间且重启后保留
  - 操作：1. POST /message，body 为 item_id=1&text=hello；2. 查询 messages 表；3. 重启服务进程；4. 再次查询 messages 表
  - 预期：messages 表新增一行，sender_id IS NULL，text='hello'，timestamp 符合 ISO8601 UTC 格式（如 2024-05-20T14:23:17Z）；重启前后该记录完全一致

- **测试 08 · R04**。卖家登录后，在‘我的商品’页正确聚合并倒序展示关联留言
  - 操作：1. 以 seller 用户登录；2. GET /my_items；3. 解析响应中每件商品的留言区域；4. 对某 item_id 手动执行 SELECT * FROM messages WHERE item_id = ? ORDER BY timestamp DESC
  - 预期：/my_items 页面中每件商品下方留言列表与 SQL 查询结果完全一致，按 timestamp DESC 排序；无跨 item_id 数据混入

- **测试 09 · R05**。卖家点击‘标记已售’后，数据库状态变更、页面刷新显示‘已售’且重启后持久化
  - 操作：1. 以 seller 用户登录；2. POST /item/1/mark_sold；3. 查询 items 表 id=1 记录；4. 重启服务；5. 再次查询 items 表
  - 预期：首次 POST 返回 302 → /my_items；items.status == 'sold'；重启后 status 仍为 'sold'；GET /item/1 页面中明确显示‘已售’文本（非 JS 动态插入）

- **测试 10 · R06**。/admin/activate 表单渲染含正确 CSRF token 且提交后激活指定邮箱
  - 操作：1. GET /admin/activate；2. 提取 hidden csrf_token 字段值；3. 计算 hmac.digest(admin_csrf_secret, email.encode(), 'sha256')[:16].hex()；4. POST 表单，含 email 和该 token；5. 查询 users 表对应 email 记录
  - 预期：GET 响应 HTML 中存在 name='csrf_token' 的 hidden 字段；其值等于步骤 3 计算结果；POST 成功返回 200 含‘已激活’文本；users.is_active == 1

- **测试 11 · R06**。提交错误 CSRF token 或非法邮箱格式，/admin/activate 返回 403 或 400
  - 操作：1. GET /admin/activate 获取真实 token；2. 修改 token 末尾一位；3. POST 表单；4. 再次 POST，email 设为 'invalid-email'；5. 观察响应状态码
  - 预期：步骤 3 返回 403；步骤 4 返回 400；users 表无变更；数据库无副作用

- **测试 12 · R07**。SMTP 不可用时首页注入 SMTP 故障提示及 /admin/activate 链接
  - 操作：1. 启动前设 SMTP_HOST=''；2. 启动服务；3. GET /；4. 检查响应 HTML 中是否存在 class="smtp-alert" 的 div，内含指定文本及指向 /admin/activate 的 a 标签
  - 预期：响应 HTML 中存在 <div class="smtp-alert">邮箱验证暂不可用，请联系管理员 <a href="/admin/activate">手动激活</a></div>；无其他异常渲染或 JS 错误

## 独立审查与遗留问题

- **重大**。R04 要求 messages.timestamp 为 ISO8601 UTC 格式（如 2024-05-20T14:23:17Z），但数据模型与接口契约中指定使用 SQLite 的 datetime('now')，该函数返回本地时区时间（受系统 timezone 影响），不保证 UTC；且测试用例要求 timestamp 字段值为 '2024-05-20T14:23:17Z'，而 SQLite 默认无时区标识，无法满足严格 UTC 格式与字符串匹配验证。
  - 建议修正：将 messages.timestamp 字段生成逻辑从 SQLite datetime('now') 改为 Python 端生成：在 INSERT 前调用 datetime.now(timezone.utc).isoformat()（需 import datetime, timezone），确保写入的字符串为带 'Z' 后缀的 UTC ISO8601 格式；同时在 CREATE TABLE 中移除 DEFAULT (datetime('now'))，改由应用层显式赋值。此修正覆盖 R04①、R04③、R05④对 timestamp 的 UTC 要求，并使测试断言可稳定通过。

- **重大**。/activate?token=xxx 接口的幂等性设计存在逻辑矛盾：测试用例要求二次请求返回 404，但数据模型说明中称 'token 不被清空'，而 UPDATE 语句 WHERE email = ? AND token = ? 在首次激活后 users.is_active 已为 1，但 token 字段仍保留原值，导致二次请求仍能匹配行（因 email 和 token 均未变），UPDATE rowcount > 0，无法触发 404；这违反 R01 验收标准④‘二次请求返回 404’及接口契约中‘token 单次有效’承诺。
  - 建议修正：激活成功后必须清除或失效 token：在 UPDATE users SET is_active = 1, token = NULL WHERE email = ? AND token = ? 中增加 token = NULL（或 token = ''），确保 WHERE 条件在二次请求时必然不匹配（email 存在但 token 为 NULL/空）；同时在数据库 schema 中将 users.token 定义为 TEXT 允许 NULL（当前未声明 NOT NULL，但需明确允许），并更新所有 token 生成/存储逻辑以兼容 NULL 值。此修正确保 token 单次有效、二次请求 UPDATE 匹配 0 行，返回 404，符合 R01④和接口契约。

# 轻量二手交易平台 MVP 规格说明书 · 设计规格

已确认

本规格定义首版可运行的本地化二手交易平台核心能力：支持两个真实用户完成注册、发布、浏览、留言、状态标记全流程；所有数据持久化至 SQLite 并重启不丢失；界面适配手机浏览器；零外部服务依赖（SMTP 可选模拟），满足‘简单、基本功能即可’硬约束。

## 需求与验收标准

| 编号 | 优先级 | 需求 | 验收标准 |
| --- | --- | --- | --- |
| R01 | Must | 用户可通过邮箱+密码完成注册，注册后账户默认未激活（is_active = FALSE）；系统生成含唯一 token 的激活链接，通过 SMTP 或文件日志方式送达。 | ① 注册提交后，数据库 users 表中对应记录 is_active = 0；② 若 SMTP_HOST != 'file://'，smtplib 成功发送含有效 /activate?token=xxx 链接的 HTML 邮件；③ 若 SMTP_HOST == 'file://'，./maillog.txt 中生成含可点击 token 的完整邮件内容；④ 手动访问该链接后，users.is_active 更新为 1。 |
| R02 | Must | 用户登录后可发布二手商品，包含标题、价格、描述、单张 JPG/PNG 图片（≤5MB）；图片文件名经 os.path.basename() 提取并校验扩展名白名单，保存至 ./uploads/，路径存入 SQLite。 | ① 前端 input accept='image/jpeg,image/png' 且 JS 校验 file.size ≤ 5242880；② 后端调用 os.path.basename() 提取原始文件名，拒绝含 '/'、'..' 或非 .jpg/.jpeg/.png（忽略大小写）的文件；③ 上传成功后，./uploads/ 下存在合法命名文件，items 表中 image_path 值为相对路径（如 uploads/abc123.jpg）；④ 重启服务后该文件与数据库记录仍存在。 |
| R03 | Must | 未登录用户可浏览商品列表及详情页；详情页展示脱敏手机号（格式：138****1234），原始号码仅存于数据库，前端不得泄露完整值。 | ① 任意商品详情页中，手机号显示为 4 位星号掩码格式（如 138****1234）；② 查看页面源码或 DevTools Elements 面板，确认 DOM 中无完整手机号明文；③ 数据库 users 表中 phone 字段存储完整号码（如 13812341234）。 |
| R04 | Must | 买家可在商品详情页提交站内留言，留言内容（sender_id, item_id, text, timestamp）持久化至 SQLite messages 表；卖家登录后可在‘我的商品’页查看按时间倒序排列的留言。 | ① 提交留言后，messages 表新增记录，字段非空且 timestamp 为当前 UTC 时间；② 卖家登录后，‘我的商品’页列出其发布的所有商品，并为每件商品显示关联留言（按 timestamp DESC 排序）；③ 重启服务后 messages 表数据完整保留。 |
| R05 | Must | 卖家可在‘我的商品’页将商品状态由‘上架’切换为‘已售’，状态变更实时更新数据库 items.status 字段；UI 清晰标识当前状态。 | ① 点击‘标记已售’按钮后，items.status 从 'listed' 更新为 'sold'；② 页面立即刷新显示‘已售’标签（非 JavaScript 临时样式）；③ 列表页中该商品条目同步显示‘已售’状态；④ 重启服务后状态值不变。 |
| R06 | Must | 提供管理员后台入口 /admin/activate，支持按邮箱搜索未激活用户并一键激活（无需额外权限校验），表单含 CSRF token 防护。 | ① 访问 /admin/activate 显示含 email 输入框与‘激活’按钮的表单；② 表单包含隐藏 CSRF token 字段且提交时校验通过；③ 输入未激活邮箱（如 test@example.com）并提交，users.is_active 更新为 1；④ 无登录态或权限控制，开发期默认开放。 |
| R07 | Should | 当 SMTP 连通性检测失败时，首页应显示清晰提示‘邮箱验证暂不可用，请联系管理员’，并提供指向 /admin/activate 的显眼链接。 | ① 启动服务前设置 SMTP_HOST='' 或无效地址；② 启动后访问首页，DOM 中存在文本‘邮箱验证暂不可用，请联系管理员’；③ 该文本旁有超链接指向 /admin/activate，点击可跳转。 |

## 模块与需求追溯

| 编号 | 名称 | 职责 | 来源需求 |
| --- | --- | --- | --- |
| MOD-01 | 用户认证模块 | 处理邮箱注册、token 生成与验证、密码哈希存储、登录会话管理、is_active 状态维护。 | R01 |
| MOD-02 | 商品管理模块 | 实现商品 CRUD、图片上传校验与存储、状态（listed/sold）管理、列表与详情页渲染。 | R02、R05 |
| MOD-03 | 留言交互模块 | 接收买家留言请求、写入 messages 表、为卖家聚合展示留言。 | R04 |
| MOD-04 | 后台管理模块 | 提供 /admin/activate 端点，支持搜索邮箱并更新 users.is_active，含 CSRF 防护。 | R06、R07 |
| MOD-05 | 前端展示模块 | 响应式 HTML/CSS/JS 实现列表页、详情页、表单页；动态脱敏手机号；适配移动端输入。 | R02、R03、R04、R05、R07 |

## 接口契约

| 编号 | 名称 | 调用方 | 被调用方 | 约定 |
| --- | --- | --- | --- | --- |
| INT-01 | 注册与激活接口 | MOD-01 | MOD-04 | POST /register → 创建 users(is_active=0)；GET /activate?token=xxx → 验证 token 并设 is_active=1；GET /admin/activate → 渲染搜索表单；POST /admin/activate → 按 email 设 is_active=1 |
| INT-02 | 商品发布与展示接口 | MOD-02 | MOD-05 | GET / → 渲染商品列表；GET /item/<id> → 渲染详情页（含脱敏手机号、留言表单）；POST /item → 创建 items + 保存图片至 ./uploads/ |
| INT-03 | 留言提交与查询接口 | MOD-03 | MOD-02 | POST /message → 插入 messages(sender_id,item_id,text,timestamp)；GET /my-items → 返回 seller 的 items 及关联 messages（JOIN） |

## 约束

- 不可依赖外部支付网关、云存储、短信服务、WebSocket 或非浏览器原生能力。
- 不可实现即时聊天、AI估价、LBS推荐、多平台登录、物流轨迹等高阶功能。
- 所有代码须可用 Python 标准库（smtplib/ssl/http.server/sqlite3）+ 原生 HTML/CSS/JS 实现。
- MVP 必须在单人 2 周内完成本地部署与端到端验证。

## 待验证假设

- SMTP 可配置为 Gmail App Password 或本地 Postfix；若不可用，允许通过 /admin/activate 或 sqlite3 命令行手动激活（开发期兜底）。
- 用户接受站内留言为主、脱敏手机号为辅的联系方式（非强制实时 IM）。
- 图片上传单图 ≤ 5MB，前端通过 accept 属性与 JS size 校验，后端不做重复校验。
- SQLite 数据库存储所有业务数据（users/items/messages），无外部数据库依赖。
- 响应式 CSS 基于 Flexbox + viewport meta，覆盖主流手机浏览器（Chrome/Safari/Firefox on iOS/Android）。
- Python 标准库 http.server 或 Flask（轻量封装）作为 Web 框架，无第三方 Web 框架强依赖。
- 讨论中尚未解决的约束、假设或剩余风险：ASM-001-1 待核查 用户能自行配置SMTP服务（如使用Gmail App Password或本地Postfix），或接受首次注册邮件延迟/失败时通过后台SQL手动激活账号（运营兜底）。。验证方案 在本地Docker环境部署后，用真实Gmail账户测试注册流程；若失败，则验证是否可通过sqlite3命令行工具UPDATE users SET is_active=1 WHERE email='test@example.com'完成人工激活。；OBJ-003 ASM-001-1 假设用户能自行配置 SMTP（Gmail App Password 或本地 Postfix），但未提供任何现场证据或配置文档支持该能力；普通终端用户无 Linux 邮件服务运维经验，Gmail App Password 需开启两步验证并创建专用密钥，流程复杂且易失败；若 SMTP 不可用，依赖‘后台SQL手动激活’将使非技术人员无法完成端到端验证，直接违反 AC-001 ‘两个真实用户可在不同浏览器完成全流程’。该假设未被验证，构成交付风险。；OBJ-005 ASM-001-1 声称‘用户能自行配置SMTP服务（如Gmail App Password或本地Postfix）’，但该能力并非普遍具备：普通用户缺乏 Postfix 配置经验，Gmail App Password 要求启用两步验证且可能被组织策略禁用；若用户环境为纯离线局域网（如社区活动中心无外网），SMTP 配置不可行。此时 claim CLM-001 所依赖的‘邮箱验证保障基础可追溯性’将失效，举报溯源与用户中心功能无法启动。

## 决策与实施状态

OPT-001@v2 · 可进入后续设计

相关决策 ADR-005、ADR-006

### 用户明确要求

| 编号 | 内容 |
| --- | --- |
| PS-001 | 我想简单做一个类似闲鱼这样的二手交易平台，不需要很复杂具备基本功能即可 |
| HC-01 | 我想简单做一个类似闲鱼这样的二手交易平台，不需要很复杂具备基本功能即可 |

### 自主推断的需求

| 编号 | 内容 |
| --- | --- |
| PG-001 | 支持个人用户完成二手物品的发布、浏览、沟通与交易达成的基础闭环。 |
| PG-002 | 围绕「我想简单做一个类似闲鱼这样的二手交易平台，不需要很复杂具备基本功能即可」先做能体验核心用户流程的最小版本。推迟次要功能，未明确的范围和限制留作待确认项。 |
| SO-001 | MVP必须可在单人2周内用Python标准库+SQLite+基础HTML/CSS/JS本地部署完成；不可依赖外部支付网关、云存储、短信服务或非浏览器原生能力。 |
| NG-001 | 不实现即时聊天、AI估价、内容feeds流、LBS精准推荐、多平台登录（如支付宝一键授权）、第三方支付通道对接（如微信/支付宝SDK）、物流轨迹集成。 |
| PF-001 | 优先选用Python标准库+SQLite组合以降低部署门槛；界面应适配手机浏览器（响应式）；图片上传支持JPG/PNG且单图≤5MB；用户注册登录宜采用邮箱+密码（规避短信服务依赖）。 |
| AC-001 | 首版可运行：本地启动后，两个真实用户可在不同浏览器完成注册、发布、浏览、详情查看、联系方式获取全流程；所有操作数据写入SQLite且重启不丢失；无崩溃、白屏、404等阻断性错误。 |

### 硬约束

| 编号 | 内容 |
| --- | --- |
| HC-01 | 我想简单做一个类似闲鱼这样的二手交易平台，不需要很复杂具备基本功能即可 |

### 实施前待验证条件

| 编号 | 内容 |
| --- | --- |
| OBJ-003 | ASM-001-1 假设用户能自行配置 SMTP（Gmail App Password 或本地 Postfix），但未提供任何现场证据或配置文档支持该能力；普通终端用户无 Linux 邮件服务运维经验，Gmail App Password 需开启两步验证并创建专用密钥，流程复杂且易失败；若 SMTP 不可用，依赖‘后台SQL手动激活’将使非技术人员无法完成端到端验证，直接违反 AC-001 ‘两个真实用户可在不同浏览器完成全流程’。该假设未被验证，构成交付风险。。下一步 必须在 validation_plan 中明确加入 SMTP 失败后的兜底操作步骤：① 启动服务后自动检测 smtplib 连通性；② 若失败，UI 显示清晰提示‘邮箱验证暂不可用，请联系管理员’并引导至 /admin/activate 页面；③ 该页面需提供搜索邮箱+一键激活按钮，且无需额外权限校验（开发期默认开放）。 |
| OBJ-005 | ASM-001-1 声称‘用户能自行配置SMTP服务（如Gmail App Password或本地Postfix）’，但该能力并非普遍具备：普通用户缺乏 Postfix 配置经验，Gmail App Password 要求启用两步验证且可能被组织策略禁用；若用户环境为纯离线局域网（如社区活动中心无外网），SMTP 配置不可行。此时 claim CLM-001 所依赖的‘邮箱验证保障基础可追溯性’将失效，举报溯源与用户中心功能无法启动。。下一步 必须验证 fallback 路径是否真正可用：在无网络且禁用 SMTP 的环境下，执行 sqlite3 db.sqlite 'UPDATE users SET is_active=1 WHERE email="test@example.com"' 后，用户能否成功登录并发布商品？需在 validation_plan 中明确此离线兜底流程的端到端测试步骤，否则 AC-001（无阻断性错误）不成立。 |

## 需求来源

| 需求编号 | 来源 | 依据 |
| --- | --- | --- |
| R01 | ADR-005 | ADR-005 明确采用邮箱验证注册（DIM-001-CH-01），并说明‘邮箱激活注册，防止机器人批量注册；数据库users表显式包含is_active BOOLEAN DEFAULT FALSE字段’，直接对应 R01 的注册未激活、token 链接生成与激活机制。其 consequences 中‘SMTP模拟后端支持SMTP_HOST == 'file://'时写入./maillog.txt’亦覆盖 R01 的③验收项。 |
| R02 | ADR-005、ADR-006 | ADR-005 提出‘图片存本地文件系统+路径存SQLite（DIM-004-CH-01）’及‘上传逻辑强制调用os.path.basename()并校验jpg/jpeg/png白名单扩展名’；ADR-006 进一步确认该机制已落地以封堵路径遍历漏洞。二者共同支撑 R02 全部四条验收条件，包括文件名校验、白名单、本地存储、路径存库及重启持久性。 |
| R03 | USER-IDEA | USER-IDEA 提出‘类似闲鱼这样的二手交易平台’，闲鱼类平台普遍对联系方式做前端脱敏展示以保护隐私；R03 描述的脱敏规则（138****1234）、DOM 无明文、数据库存完整值，是二手交易场景中防止号码爬取与骚扰的典型且必要实现，属 USER-IDEA 隐含但可推导的核心用户需求。 |
| R04 | ADR-005 | ADR-005 明确选择‘站内异步留言（DIM-002-CH-01）’，并说明‘留言数据持久化至SQLite，卖家登录后集中查看，支持按时间排序’，完全匹配 R04 的①②③验收项，包括 messages 表结构、timestamp 记录、seller 查看路径及重启持久性。 |
| R05 | ADR-005 | ADR-005 选定‘商品两态手动切换（DIM-003-CH-01）’，并说明‘商品状态仅‘上架’/‘已售’二值，UI清晰标识，状态变更触发数据库更新’，直接满足 R05 四条验收条件：status 字段更新、页面刷新显示、列表同步、重启不变。 |
| R06 | ADR-005 | ADR-005 后果中明确列出‘/admin/activate端点提供CSRF保护的激活表单’，并描述其功能为‘按邮箱搜索未激活用户并一键激活’，与 R06 的①②③④验收项逐条对应，包括路径、CSRF token、email 搜索、is_active 更新及开发期开放策略。 |
| R07 | ADR-005 | ADR-005 后果中提及‘SMTP模拟后端支持SMTP_HOST == 'file://'时写入./maillog.txt’，隐含 SMTP 不可用场景；R07 要求 SMTP 失败时首页提示并链接至 /admin/activate，属对 ADR-005 所选方案的健壮性补充，其存在必要性由 ADR-005 中 SMTP 依赖的部署配置属性和 OBJ-003/OBJ-005 揭示的风险共同支撑。 |

## 待验证条件与剩余风险

| 编号 | 内容 |
| --- | --- |
| OBJ-003 | ASM-001-1 假设用户能自行配置 SMTP（Gmail App Password 或本地 Postfix），但未提供任何现场证据或配置文档支持该能力；普通终端用户无 Linux 邮件服务运维经验，Gmail App Password 需开启两步验证并创建专用密钥，流程复杂且易失败；若 SMTP 不可用，依赖‘后台SQL手动激活’将使非技术人员无法完成端到端验证，直接违反 AC-001 ‘两个真实用户可在不同浏览器完成全流程’。该假设未被验证，构成交付风险。。下一步 必须在 validation_plan 中明确加入 SMTP 失败后的兜底操作步骤：① 启动服务后自动检测 smtplib 连通性；② 若失败，UI 显示清晰提示‘邮箱验证暂不可用，请联系管理员’并引导至 /admin/activate 页面；③ 该页面需提供搜索邮箱+一键激活按钮，且无需额外权限校验（开发期默认开放）。 |
| OBJ-005 | ASM-001-1 声称‘用户能自行配置SMTP服务（如Gmail App Password或本地Postfix）’，但该能力并非普遍具备：普通用户缺乏 Postfix 配置经验，Gmail App Password 要求启用两步验证且可能被组织策略禁用；若用户环境为纯离线局域网（如社区活动中心无外网），SMTP 配置不可行。此时 claim CLM-001 所依赖的‘邮箱验证保障基础可追溯性’将失效，举报溯源与用户中心功能无法启动。。下一步 必须验证 fallback 路径是否真正可用：在无网络且禁用 SMTP 的环境下，执行 sqlite3 db.sqlite 'UPDATE users SET is_active=1 WHERE email="test@example.com"' 后，用户能否成功登录并发布商品？需在 validation_plan 中明确此离线兜底流程的端到端测试步骤，否则 AC-001（无阻断性错误）不成立。 |

### ADR-005 · 轻量账户+站内留言+两态管理+本地图存 · v2

按硬约束、重大异议及可验证前提筛选后排序。综合评分 4.225，有效支持 100%。实现成本与复杂度：12人日（含：注册登录模块3d、商品CRUD+图片上传3d、留言系统3d、状态管理1d、响应式UI与路由2d）

CLM-007 · CLM-001 · CLM-003 · CLM-004 · OBJ-003 · OBJ-005 · OBJ-008

### ADR-006 · 落实 OBJ-008 的复核结果 · v2

当前方案 v2 在 features 和 implementation_path 中明确声明上传逻辑强制调用 os.path.basename() 并校验 jpg/jpeg/png 白名单扩展名（忽略大小写），且 history 中 PM 的修订说明确认该机制已落地，直接封堵路径遍历漏洞，满足 AC-001 ‘无崩溃、无数据泄露’要求。

CLM-007 · CLM-001 · CLM-003 · CLM-004 · OBJ-008

# 轻量二手交易平台 MVP 规格说明书 开发任务与执行编排
最大并行任务数 2
| 任务 | 类型 | 负责人 | 来源需求 | 模块 | 依赖 | 交付物 | 完成标准 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T001 实现用户注册与 token 激活逻辑（MOD-01） | code | Backend | R01 | MOD-01 | 无 | app/auth.py / app/templates/register.html / app/templates/activate.html | POST /register 接收 email/password，生成 SHA256 salt+hash 密码，写入 users(email, password_hash, is_active=0, created_at)； / GET /activate?token=xxx 解析 token（HMAC-SHA256 + timestamp），验证未过期且匹配数据库 pending_tokens，更新对应 users.is_active=1； / users 表中新增 pending_tokens 表（token, user_id, expires_at）用于存储一次性激活凭证； / 注册成功后返回 302 跳转至 /register-success，页面显示‘请查收邮件完成激活’； / SQLite 初始化脚本包含 users(id,email,password_hash,is_active,created_at) 和 pending_tokens(id,token,user_id,expires_at) 表结构 |
| T002 实现商品发布与图片上传（MOD-02） | code | Backend | R02 | MOD-02 | T001 | app/items.py / app/uploads/ / app/static/css/upload.css | POST /item 接收 title/price/description/image，调用 os.path.basename() 提取文件名，拒绝含 '/' 或 '..' 的路径； / 校验文件扩展名（.jpg/.jpeg/.png 忽略大小写），拒绝其他类型； / 图片保存至 ./uploads/<uuid4>.jpg（保留原始扩展名小写），items 表写入 image_path='uploads/abc123.jpg'； / 重启服务后 items 表 image_path 字段值与 ./uploads/ 下对应文件均存在且可被 GET /static/<path> 访问； / items 表包含 status TEXT DEFAULT 'listed' 字段，初始值为 'listed' |
| T003 实现留言提交与查询（MOD-03） | code | Backend | R04 | MOD-03 | T001, T002 | app/messages.py / app/templates/my-items.html | POST /message 接收 item_id/text，插入 messages(sender_id, item_id, text, timestamp UTC)； / GET /my-items 查询当前登录用户发布的所有 items，并 JOIN messages ON items.id = messages.item_id，按 timestamp DESC 排序； / messages 表包含 sender_id INTEGER NOT NULL（外键 users.id）、item_id INTEGER NOT NULL（外键 items.id）、text TEXT NOT NULL、timestamp TEXT NOT NULL（ISO8601 UTC）； / 重启服务后 messages 表数据完整，无丢失或乱序； / my-items.html 使用 <ul> 渲染每件商品及关联留言列表，留言按时间倒序排列 |
| T004 实现响应式前端展示（MOD-05） | code | Frontend | R02, R03, R04, R05, R07 | MOD-05 | T001, T002, T003 | app/templates/index.html / app/templates/item-detail.html / app/static/css/main.css / app/static/js/main.js | index.html 使用 Flexbox 布局，商品卡片在手机宽度下垂直堆叠，CSS media query max-width: 768px 生效； / item-detail.html 中手机号 DOM 文本为 '138****1234'（4 星号），DevTools Elements 面板确认无完整 phone 字符串； / item-detail.html 包含留言表单（textarea + submit），提交后 POST /message 并 reload； / my-items.html 中每件商品下方显示 '标记已售' 按钮，点击后发送 POST /item/<id>/sold，页面刷新后显示 '已售' 标签（非 JS 临时样式）； / 首页 DOM 中存在文本 '邮箱验证暂不可用，请联系管理员' 及指向 /admin/activate 的 a 标签（当 SMTP 不可用时） |
| T005 实现后台激活管理端点（MOD-04） | code | Backend | R06, R07 | MOD-04 | T001 | app/admin.py / app/templates/admin-activate.html | GET /admin/activate 返回 HTML 表单，含 email 输入框、隐藏 input[name='csrf_token']（值为 HMAC-SHA256(session_id+secret)）； / POST /admin/activate 校验 csrf_token 与 session 匹配，若失败返回 403； / POST 成功后执行 UPDATE users SET is_active = 1 WHERE email = ? AND is_active = 0； / grep -r "session\ current_user\ is_authenticated\ login_required" app/admin.py   grep -v "csrf" 返回空（证明无登录态或权限控制逻辑）； / SQLite 初始化脚本确保 users 表含 is_active BOOLEAN DEFAULT 0 |
| T006 实现 SMTP 连通性检测与首页提示（MOD-04, MOD-05） | code | Backend | R07 | MOD-04, MOD-05 | T005 | app/smtp_check.py / app/templates/base.html | 服务启动时调用 smtplib.SMTP().connect(SMTP_HOST, SMTP_PORT)，捕获 socket.error 或 smtplib.SMTPConnectError； / 若连接失败，全局变量 smtp_available = False，并在 base.html 中条件渲染 '邮箱验证暂不可用...' 提示文本； / base.html 中该提示旁嵌入 <a href='/admin/activate'>联系管理员</a> 链接； / SMTP_HOST 环境变量为空或 'file://' 时，强制设 smtp_available = False； / ./maillog.txt 在 SMTP_HOST == 'file://' 时追加完整邮件内容（含可点击 /activate?token=xxx 链接） |
| T007 人工验收管理员激活功能（R06） | human | QA | R06 | MOD-04, MOD-05 | T005, T004 | validation_report_R06.pdf | 访问 /admin/activate，确认返回 HTTP 200 状态码，响应体 HTML 包含 email 输入框与‘激活’按钮； / 查看页面源码，确认存在隐藏字段 <input type='hidden' name='csrf_token' value='[non-empty-string]'>； / 输入未激活邮箱 test@example.com 并提交，验证 SQLite 中 users.is_active 更新为 1； / 访问 /admin/activate 时响应状态码=200、无 302/403 响应头、响应体 HTML 含 email 输入框、DOM 中无‘请先登录’等登录提示文本、无跳转 JS； / 重启服务后再次访问 /admin/activate，功能仍可用（HTTP 200 + 表单渲染）； / validation_report_R06.pdf 记录上述 5 步操作截图与 SQL 查询结果 |
| T008 端到端验收所有 Must 需求（R01–R06） | test | QA | R01, R02, R03, R04, R05, R06 | MOD-01, MOD-02, MOD-03, MOD-04, MOD-05 | T001, T002, T003, T004, T005, T007 | test/e2e_ac001.py / test/report_ac001.html | 两个真实用户（U1/U2）在不同浏览器完成：U1 注册→激活→发布商品→U2 浏览→详情页→留言→U1 登录→my-items 查看留言→标记已售； / 全程无崩溃/白屏/404，所有操作数据写入 SQLite 且重启不丢失； / U1 发布图片后，./uploads/ 存在合法文件，items.image_path 值正确； / U2 在详情页看到脱敏手机号（138****1234），DOM 中无完整号码； / U1 标记已售后，items.status 变为 'sold'，列表页同步显示‘已售’标签； / R06 已由 T007 独立验收通过，本测试不重复执行其验证步骤； / test/report_ac001.html 包含每步截图、SQL 查询输出、HTTP 状态码日志 |
| T009 源码级验证 /admin/activate 无登录态或权限控制（R06） | code | Backend | R06 | MOD-04 | T005 | app/admin.py.grep_log / app/admin.py.diff_snapshot | 执行命令：grep -r "session\ current_user\ is_authenticated\ login_required" app/admin.py   grep -v "csrf" > app/admin.py.grep_log； / 检查 app/admin.py.grep_log 文件内容为空； / 执行命令：git diff HEAD -- app/admin.py > app/admin.py.diff_snapshot； / app/admin.py.diff_snapshot 中不包含任何 session/role 相关函数调用或装饰器； / 交付物 app/admin.py.grep_log 与 app/admin.py.diff_snapshot 均存在于项目根目录 |

## 预计执行排期
| 任务 | 批次 | 开始（小时） | 完成（小时） |
| --- | --- | --- | --- |
| T001 | 1 | 0 | 0.3 |
| T002 | 2 | 0.3 | 5.3 |
| T005 | 2 | 0.3 | 4.3 |
| T009 | 3 | 4.3 | 5.8 |
| T003 | 4 | 5.3 | 9.3 |
| T006 | 5 | 5.8 | 8.8 |
| T004 | 6 | 9.3 | 16.3 |
| T007 | 7 | 16.3 | 18.3 |
| T008 | 8 | 18.3 | 24.3 |

批次为建议计划。完成状态以独立验收和人工签收为准。