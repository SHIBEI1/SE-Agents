# 校园社团活动管理平台 验收清单

本清单对应首版八项 Must 需求，供人工验收与自动化验收对照使用。文中的命令均在项目根目录执行；测试使用隔离的临时数据库与本机动态端口，不依赖已有数据或后台服务。

## 一、环境与启动

- 运行环境：Python 3.11+，仅使用标准库，无需 pip 安装第三方依赖。
- 环境变量：
  - `HOST`：监听地址，默认 `0.0.0.0`。
  - `PORT`：监听端口，默认 `8000`。
  - `DB_PATH`：SQLite 文件路径，默认基于项目目录的绝对路径（`campus.db`）。
  - `SESSION_TTL_HOURS`：会话有效期，默认 `24`。
  - `ADMIN_PASSWORD`：验收环境注入的管理员初始口令，用于创建或校验 `admin` 账号。
  - `JWT_SECRET`：验收环境提供的密钥材料（首版会话为 `sessions` 表随机标识，不签发 JWT，仅作为环境变量保留读取）。
- 初始化数据库：首次启动服务时 `app.py` 自动建表与视图；如需演示数据，运行 `python3 scripts/seed_demo.py`（仅测试/演示使用，正式空库不会自动写入虚构记录）。
- 启动服务：使用 README 提供的启动命令，命令见 README 的启动章节（独立一行）。

<!-- project-startup -->

- 访问入口：`http://<HOST>:<PORT>/`。

## 二、测试命令

```bash
python3 -m unittest discover -s tests -v
```

单独执行某一测试文件：

```bash
python3 -m unittest tests/test_validation.py -v
python3 -m unittest tests/test_auth_activity.py -v
python3 -m unittest tests/test_registration_role.py -v
python3 -m unittest tests/test_acceptance_e2e.py -v
```

说明：测试会自动发现 `tests/` 下所有 `unittest.TestCase` 测试方法；`test_acceptance_e2e.py` 会自行申请空闲端口、设置 `HOST/PORT/DB_PATH` 并启动临时服务，运行结束后回收子进程与临时数据库。

## 三、Must 需求验收步骤与预期结果

### 1. F3d0342ee6b 账号注册登录与角色区分（M1）

1. 打开 `/login`，填写唯一用户名、密码（至少 6 位）、显示姓名，选择角色后提交注册。
   - 预期：返回 201 与 `{user_id,username,role,display_name}`，不包含密码或哈希；数据库中 `password_hash` 为 PBKDF2 哈希且含随机盐。
2. 使用错误密码登录。
   - 预期：返回 401，不创建会话。
3. 使用正确密码登录。
   - 预期：返回 200，响应含角色，`Set-Cookie` 含 `session_id`（`HttpOnly; SameSite=Lax`）；未登录访问 `/api/me` 返回 401。
4. 用同一用户名再次注册。
   - 预期：返回 409，不新增账号。
5. 点击退出登录后直接访问 `/api/me` 或 `/activities`。
   - 预期：返回 401 或跳转登录页；会话行已删除。

### 2. Ffaeef72ce6 负责人创建、编辑并发布活动（M2）

1. 负责人登录后打开 `/leader/activities`，填写名称、时间（`YYYY-MM-DDTHH:MM`）、地点、说明后创建。
   - 预期：返回 201，`status=draft`，仅本人 `/api/activities/mine` 可见。
2. 编辑该活动并保存。
   - 预期：返回 200，字段更新并刷新 `updated_at`。
3. 另一位负责人尝试编辑或发布该活动。
   - 预期：返回 403，数据不变。
4. 提交缺失字段、纯日期或空 `starts_at`。
   - 预期：返回 422，`error.fields` 逐字段给出错误，不保存。
5. 发布活动。
   - 预期：返回 200，`status=published` 并写入 `published_at`，学生列表可见。

### 3. F86199b2930 学生浏览活动并报名（M3）

1. 学生登录后打开 `/activities`。
   - 预期：仅显示已发布活动的名称、时间、地点、说明；草稿不出现。
2. 点击报名。
   - 预期：返回 201 与 `{activity_id,student_id,status:"registered",registered_at}`，按钮变为已报名。
3. 再次报名同一活动。
   - 预期：返回 409（已报名），`registrations` 行数不变。
4. 未登录调用报名接口。
   - 预期：返回 401。
5. 负责人或管理员调用报名接口。
   - 预期：返回 403，不生成记录。

### 4. Fb3ebc0c9a9 负责人查看并筛选报名名单（M3）

1. 负责人打开 `/leader/activities/{id}/roster`。
   - 预期：显示活动名称、报名学生的账号、姓名、报名时间。
2. 在筛选框输入账号或姓名的部分关键词。
   - 预期：表格仅显示匹配记录；清空后恢复全部。
3. 无报名活动查看名单。
   - 预期：显示空状态说明，不出现其他活动记录。
4. 其他负责人、学生、管理员访问该名单接口。
   - 预期：403；未登录 401。

### 5. F4d808d56ea 管理员只读查看活动与报名汇总（M4）

1. 管理员打开 `/admin/activities`。
   - 预期：列出全部草稿与已发布活动，含负责人账号、状态、开始时间、报名人数（来自 `activity_read_summary`）。
2. 点击详情进入 `/admin/activities/{id}`。
   - 预期：显示活动信息、报名人数与报名学生摘要。
3. 刷新页面。
   - 预期：数据与报名记录一致，查看不改变任何行。
4. 学生或负责人访问汇总接口。
   - 预期：403，不返回汇总数据。

### 6. F4d92583a0c 浏览器打印名单页（M3）

1. 负责人名单页点击“打印名单”。
   - 预期：触发 `window.print()`；打印视图含活动名称、当前可见名单、打印时间（`YYYY-MM-DD HH:mm`）。
2. 筛选状态再打印。
   - 预期：打印内容与当前可见筛选结果一致。
3. 空名单打印。
   - 预期：打印页显示空名单说明并含打印时间，不报错。
4. 学生或管理员访问 `/leader/activities/{id}/roster` 与 `/activities/{id}/roster/print`。
   - 预期：服务端 403 或跳转登录，不渲染可编辑内容与名单数据。
5. 运行环境不支持 `window.print` 时。
   - 预期：打印按钮不显示。

### 7. F711d58dcbc 管理员角色边界（M4）

1. 管理员会话调用 `POST /api/activities`、`PUT /api/activities/{id}`、`POST /api/activities/{id}/publish`、`POST /api/activities/{id}/registrations`。
   - 预期：全部 403，数据不变。
2. 管理员直接输入 `/leader/activities`、`/leader/activities/{id}`、`/leader/activities/{id}/roster`。
   - 预期：服务端 403，页面不提供编辑、发布、报名或名单操作入口。
3. 查看管理员导航与汇总页。
   - 预期：无社团审核、活动审核、基础账号维护、公告管理入口；汇总页无编辑、发布、报名、删除操作。

### 8. Fa157b27186 报名校验规则（M3）

1. 同一学生已有报名后并发重复提交。
   - 预期：唯一成功一条，其余 409，`registrations` 行数不变。
2. 不同学生报名同一活动。
   - 预期：各自生成记录，互不覆盖。
3. 报名草稿活动或不存在的活动。
   - 预期：返回 404/422，不写入。
4. 请求缺少活动标识。
   - 预期：返回 400。
5. 写锁竞争（独立连接持有写锁或测试钩子制造）。
   - 预期：返回 503，`error.message` 为“系统繁忙，请稍后重试”，整体回滚，不返回 409。
6. 未登录提交报名。
   - 预期：返回 401。

## 四、数据一致性快照比对

在关键验收步骤前后记录 `users`、`activities`、`registrations` 三表行数与内容哈希：

```bash
python3 - <<'PY'
import hashlib, sqlite3, os
p = os.environ.get('DB_PATH', 'campus.db')
conn = sqlite3.connect(p)
out = []
for t in ('users', 'activities', 'registrations'):
    rows = conn.execute('SELECT * FROM ' + t + ' ORDER BY 1').fetchall()
    s = repr(rows).encode()
    out.append((t, len(rows), hashlib.sha256(s).hexdigest()[:16]))
conn.close()
print(out)
PY
```

预期：被拒绝的请求（401/403/404/409/422/503）前后三表快照一致；只读查看与刷新不改变快照。

## 五、打印人工目视确认项

自动化测试已断言打印视图 DOM 包含活动名称、当前可见名单记录与 `YYYY-MM-DD HH:mm` 打印时间，且打印时间处于触发时刻的分钟级窗口内。以下项目需人工在浏览器打印预览中确认：

- [ ] 打印预览页首显示活动名称，与页面标题一致。
- [ ] 名单表格仅包含当前筛选结果，表头含学生账号、姓名、报名时间。
- [ ] 打印时间显示格式为 `YYYY-MM-DD HH:mm`，与系统当前时间一致（允许分钟级误差）。
- [ ] 空名单时预览显示空名单说明而非空白页或报错。
- [ ] 页面按钮、导航、提示条等非打印元素在预览中隐藏。
- [ ] 页边距与分页可读，跨页时表头重复出现（或内容不截断）。

## 六、自动化覆盖对照

| 测试文件 | 覆盖需求 | 关键断言 |
|---|---|---|
| `tests/test_validation.py` | 密码哈希、Cookie 解析、`starts_at` 校验、校验链分支、会话 TTL | 哈希格式与随机盐、纯日期/空串 422、过期会话 401 |
| `tests/test_auth_activity.py` | F3d0342ee6b、Ffaeef72ce6、Fb3ebc0c9a9、F4d808d56ea、F711d58dcbc | 注册判重、错误密码不建会话、草稿仅本人可见、越权 403、字段级 422、名单筛选 |
| `tests/test_registration_role.py` | Fa157b27186、Fb3ebc0c9a9、F4d808d56ea、F711d58dcbc | 并发重复报名单行、锁冲突 503 回滚、名单隔离、管理员写接口 403、只读快照不变 |
| `tests/test_acceptance_e2e.py` | 八项 Must 主流程 | 真实 HTTP 请求贯通注册→发布→报名→名单→汇总→打印，打印时间格式与窗口断言、管理员直访负责人页面 403 |

## 七、范围边界说明

首版不包含以下能力，验收时不应期待对应入口或接口：社团审核、活动审核、基础账号维护、公告管理、SSO、在线支付、短信/微信推送、智能推荐、报名截止自动校验、名额与候补、签到与导出、PDF 服务端生成。

首版管理员唯一职责为只读查看活动与报名汇总；名单打印为浏览器即时只读视图，不写库、不保存打印快照。

## 八、验收结论记录

| 项目 | 结论 | 备注 |
|---|---|---|
| 测试命令执行 | 待填写 | 记录实际命令与结果 |
| TC-001 ~ TC-009 | 待填写 | 逐条填写通过/不通过 |
| 数据快照一致性 | 待填写 | 记录前后哈希 |
| 打印人工目视 | 待填写 | 记录预览确认项勾选结果 |

说明：本清单中的自动化断言以源码实际提供的接口与错误码契约为准；本文不声称任何测试已通过，实际结果以执行记录为准。