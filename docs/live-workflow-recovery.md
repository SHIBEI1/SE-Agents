# SE-Agents 真实流程修复与交付报告

## 交付结论

校园自习空间查询示例已从真实模型任务续跑至任务编排，并在本地修订后通过冷启动和浏览器验收。原始自动构建保留 partial 状态。下载[已验证的演示包](./campus-demo.zip)，解压后进入 campus-demo，执行 `python demo.py`。使用 Python 3.11 标准库。管理员账号为 admin，临时密码在终端显示，已有 ADMIN_PASSWORD 时使用该变量。演示数据为虚构样例，关闭后清理。持久化模式见包内 README。

## 任务一　设计修订和独立复核

- 改动文件包括 `assignment-3/assignment3/design_recheck.py`、`integration/workflow.py`、`integration/prompts.py`、`integration/budgets.py`、`integration/presentation.py`、`tests/test_design_recheck.py`。
- 对可识别的原审查问题逐条编号，独立角色返回结论和新版设计原文。遗漏、伪引用、未处理重大问题、新增阻塞和无效复核均保留人工门禁。复核使用规格阶段预算。
- 真实验证中，第一次复核剩余发布时间异常数据的验收前置条件。退回补充隔离库夹具和 HTTP 422 断言后，第二次复核通过全部五项。原审查未完成或被隔离时仍需人工处理。

## 任务二　任务拆分、评分和续跑

- 改动文件包括 `assignment-1/assignment1/scope_repair.py`、`integration/service.py`、`integration/app.py`、`integration/workflow.py`、`integration/prompts.py` 和 `tests/test_design_recheck.py`。
- 只补全已确认设计中唯一可选的承接模块，保留修复记录，并重新执行原有校验。工作台可以从已确认设计恢复拆分。评分修复输入增加各维扣分点。多模块歧义仍须处理。
- 任务 `64ec6808bf17` 的 T010 模块漏引修复后续跑成功。计划经定向退回从 88 提高至 93 分，形成 14 个任务，交付追溯校验通过。普通选择和最终计划确认由诊断脚本模拟，未代签风险或提交虚构的用户证据。

## 任务三　项目生成、审查和冷启动

- 改动文件包括 `assignment-3/assignment3/project.py`、`assignment-3/assignment3/acceptance.py`、`integration/prompts.py`、`tests/test_project_build.py`。另对 `scripts/run_full_e2e.py` 提取审批帮助函数并删除空分支，消除 Ruff 复杂度报错。
- 大报告按章节提取单文件生成上下文，完整报告仍参与缓存标识。审查超过本地上下文上限时先缩短报告，再以完整文件为单位分批。跨批次调用关系可能漏检，仍需实跑。验收器支持中文 URL、Cookie 会话和测试环境密码，并拒绝引用当前步骤尚未捕获的变量。
- 原始构建 `956dedf529ef` 生成 17 个文件，因未启用本机执行且整包审查超过 48,000 Token 而停在 partial。另行两批模型审查完成。三个任务共 81 次调用，1,069,827 Token，低于批准的 120 万上限。诊断过程中将单次任务规格阶段上限调至 25 万，未调整仓库默认总预算。
- 本地演示版补齐包初始化、登录权限调用与请求头、表单绑定、脚本路由、测试入口、体验数据隔离、管理员备注和字段校验。保留读取管理数据的维护权限限制。验收约定将登录响应自引用改为断言管理员用户名，后续请求使用捕获的 CSRF 令牌。匿名用例显式发空 Cookie。
- 原始构建和诊断数据保留在本地忽略目录，仓库中的演示包仅包含修订版源码、说明和验收约定。新项目从零开始完全无人干预生成仍未验证。

## 测试与检查

命令在仓库根目录使用 .venv 执行。测试使用离线模型，真实模型诊断独立执行。

| 实际命令或检查 | 结果 |
| --- | --- |
| `python -m pytest -q tests/test_design_recheck.py -x --tb=short` | 首批 5 通过 |
| `python -m pytest -q tests/test_design_recheck.py tests/test_scope_delivery.py --tb=short` | 14 通过 |
| `python -m pytest -q -rs --tb=short` | 初跑 403 通过、2 失败、1 跳过。测试进程加载了较早的 Service，工作台已调用新增方法。重启全量回归后 412 通过、1 跳过，825.80 秒 |
| `python -m pytest -q -rs tests/test_project_build.py tests/test_design_recheck.py tests/test_scope_delivery.py --tb=short` | 后续补充分批审查和变量校验用例后，75 通过、1 跳过，82.19 秒。与全量结果有重叠 |
| `ruff check` 和 `git diff --check` | 均通过 |
| 从 ZIP 读取源码和验收约定，调用 `verify_project` | 38 个测试通过，12 项 HTTP 验收通过。23 个文件的 SHA-256 与冷启动记录一致 |
| `node data/live-check-20261221-125544/browser.cjs` | 独立 Playwright + Edge 验证登录、新增、编辑、发布、访客区域筛选、下架、退出和下架后不可见 |

Windows 账户缺少创建符号链接的权限，相关测试跳过。Python 内置浏览器检查因未安装 Python Playwright 而跳过，另用 Node Playwright 完成上述实测。未验证跨浏览器兼容和生产部署。
