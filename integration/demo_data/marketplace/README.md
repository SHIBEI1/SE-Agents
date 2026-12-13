# 二手交易平台

使用 Python 3.11，从项目目录运行 `python3 ./app.py`，打开浏览器访问 http://127.0.0.1:8000/。

注册后，未配置 SMTP 时可从本地 `maillog.txt` 获取一次性激活链接。管理员如需手动激活，可在启动前设置 `ADMIN_PASSWORD`，然后在「管理员激活」页面提交凭据。请勿分享本地激活日志。

登录后可发布商品及上传 JPEG/PNG 图片，访问商品详情可留言。卖家可在「我的商品」查看留言并标记已售。联系电话仅在详情展示脱敏版本。

可通过 `HOST`、`PORT`、`DB_PATH` 配置监听及 SQLite 路径，外发激活链接的地址可用 `PUBLIC_URL` 设置。默认仅监听本机。

执行 `python3 -m unittest discover -s tests -v` 运行真实 HTTP 测试。
