# 构建检查

已检查文件清单和路径，并校验 Python、JSON 和 TOML 文件的语法。源码的模型审查结果见下方。

运行验收请按 README 安装依赖、启动服务并运行项目自带测试。

## 审查结果

本轮源码审查未留下待修复项。

## 运行验收

Python 项目测试和 6 项 HTTP 验收均通过。 用时 0.7 秒。

    test_admin_requires_password_and_activates_once (test_marketplace.MarketplaceTest.test_admin_requires_password_and_activates_once) ... ok
    test_fallback_and_activation (test_marketplace.MarketplaceTest.test_fallback_and_activation) ... ok
    test_marketplace_lifecycle (test_marketplace.MarketplaceTest.test_marketplace_lifecycle) ... ok
    
    ----------------------------------------------------------------------
    Ran 3 tests in 0.353s
    
    OK
    
    按 README 启动：python3 ./app.py
    
    验收环境通过 HOST、PORT 和 DB_PATH 指定监听地址、端口和独立数据库。
    
    通过：打开首页
    
    通过：注册账号
    
    通过：未激活账号不能登录
    
    通过：管理员激活账号
    
    通过：激活后登录
    
    通过：匿名访问仍需登录才能发布
    
    127.0.0.1 - - [13/Dec/2026 16:30:07] "GET / HTTP/1.1" 200 -
    127.0.0.1 - - [13/Dec/2026 16:30:07] "POST /register HTTP/1.1" 302 -
    127.0.0.1 - - [13/Dec/2026 16:30:07] "POST /login HTTP/1.1" 401 -
    127.0.0.1 - - [13/Dec/2026 16:30:07] "POST /admin/activate HTTP/1.1" 200 -
    127.0.0.1 - - [13/Dec/2026 16:30:07] "POST /login HTTP/1.1" 302 -
    127.0.0.1 - - [13/Dec/2026 16:30:07] "GET /item/new HTTP/1.1" 302 -
