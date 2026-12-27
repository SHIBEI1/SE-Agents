# 校园社团活动管理平台

面向学生、社团负责人与学校管理员的本地运行 Web 平台。首版使用 Python 3.11 标准库（`http.server`、`sqlite3`、`unittest`）与单文件 SQLite，不依赖外部安装包。

## 首版范围

包含：
- 本地账号注册、登录、退出与会话识别；密码仅以随机盐 PBKDF2 哈希保存。
- 社团负责人创建草稿活动、编辑本人活动、发布活动。
- 学生浏览已发布活动并报名；同一学生对同一活动重复报名返回 `409`，不新增记录。
- 负责人查看本人活动报名名单，按账号或姓名关键词筛选，清空筛选恢复全部。
- 名单页使用浏览器打印能力，按当前筛选结果输出活动名称、名单与打印时间。
- 管理员只读查看全部活动及报名人数汇总与活动详情；管理员写路径统一返回 `403`。

非目标（不进入首版页面、接口与导航）：
- 校内统一身份认证 SSO、在线支付、短信/微信实时推送、智能推荐。
- 社团审核、活动审核、基础账号维护、公告管理。
- 名额与候补、签到与导出、报名截止或活动状态自动校验。
- 服务端 PDF 生成与特定 USB 打印机适配。

## 环境与依赖

- Python 3.11（仅标准库）。
- 无需执行 `pip install`。
- 可选环境变量：
  - `HOST`：监听地址，默认 `127.0.0.1`。
  - `PORT`：监听端口，默认 `8000`。
  - `DB_PATH`：SQLite 数据库路径。未设置时使用项目目录下的 `app.db` 绝对路径，不依赖启动时的工作目录。
  - `SESSION_TTL_HOURS`：会话有效小时数，默认 `24`。

## 初始化与启动

无需手动建表：应用启动时会自动初始化数据库结构（`users`、`sessions`、`activities`、`registrations` 与只读视图 `activity_read_summary`）。数据库文件默认位于项目根目录，服务重启后数据保留。

在项目根目录执行以下命令。

```bash
python3 ./app.py
```

Windows 下可将 `python3` 换成 `python`，请使用 Python 3.11 或更高版本。

若需指定数据库位置、监听端口或会话有效期，可通过环境变量覆盖上述默认值；未设置时使用默认配置。

## 演示数据（可选）

演示数据仅用于本地演示或测试，首次启动正式空库不会自动发布任何虚构记录。需要演示数据时手动运行：

```bash
python3 scripts/seed_demo.py
```

脚本在目标数据库中创建学生、社团负责人、管理员演示账号（密码以哈希保存）以及示例活动与报名；可重复执行且不会重复创建同名账号。演示账号与示例内容以脚本输出及脚本内常量为准。

## 访问与角色视图

- `/`：首页，含三类角色入口与后台入口链接。
- `/login`：登录与注册。注册时可选 `student`、`club_leader` 或 `admin`，注册后不可自行更改角色。
- `/activities`：学生活动列表与报名（需登录）。
- `/leader/activities`：负责人本人活动列表、创建、编辑与发布。
- `/leader/activities/{id}`：负责人活动编辑直达页。
- `/leader/activities/{id}/roster`：负责人本人报名名单与筛选、打印。
- `/activities/{id}/roster/print`：服务端渲染的只读打印页，内容与 `q` 筛选参数一致，含活动名称、当前名单与打印时间。
- `/admin/activities`：管理员只读活动汇总列表。
- `/admin/activities/{id}`：管理员只读活动详情与报名学生摘要。

未登录访问受保护页面由服务端 `302` 跳转 `/login`；JSON 接口未登录返回 `401`。角色不符、非 owner、管理人员写路径返回 `403`。管理员访问 `/leader/*` 页面由服务端拒绝或重定向，页面不渲染可编辑内容或名单数据。

## 退出与会话

退出接口为 `POST /api/logout`，删除服务端会话记录并清理 `session_id` Cookie。会话 Cookie 为 `HttpOnly`、`SameSite=Lax`，服务端按 `expires_at` 校验，过期返回 `401`。会话 TTL 默认 24 小时，可用 `SESSION_TTL_HOURS` 调整。

## 浏览器打印说明

- 在负责人名单页点击打印按钮，调用浏览器打印预览，无需特定 USB 打印机或服务端 PDF 生成。
- 打印内容与当前筛选结果一致；无报名时打印页显示空名单说明，不报错。
- 名单页与打印页均为即时只读视图，不写数据库。

## 测试

测试使用 `unittest`，可自动发现：

```bash
python3 -m unittest discover -s tests -v
```

也可仅运行单个测试模块，例如：

```bash
python3 -m unittest tests.test_validation -v
python3 -m unittest tests.test_registration -v
python3 -m unittest tests.test_http_pages -v
python3 -m unittest tests.test_acceptance_e2e -v
```

测试使用临时数据库与动态本机端口，不依赖外部服务，也不假设后台已有运行中的服务。

## 错误码与响应

成功响应：`{"ok":true,"data":...}`；失败响应：`{"ok":false,"error":{"code":"...","message":"...","fields":{...}}}`。

| 状态 | code | 说明 |
| --- | --- | --- |
| 400 | `BAD_REQUEST` | 请求结构或 JSON 非法 |
| 401 | `UNAUTHENTICATED` | 未登录或会话过期 |
| 403 | `FORBIDDEN` | 角色不符、非资源 owner、管理员写路径 |
| 404 | `NOT_FOUND` | 资源不存在 |
| 409 | `CONFLICT` | 用户名已存在或已报名 |
| 422 | `VALIDATION_ERROR` | 字段错误或时间无法解析，附 `fields` |
| 503 | `UNAVAILABLE` | 写锁重试耗尽，可稍后手动重试 |

页面在收到 `422` 时逐条展示 `error.fields` 字段错误；名单筛选、报名等操作失败直接提示，不自动循环重试写请求。
