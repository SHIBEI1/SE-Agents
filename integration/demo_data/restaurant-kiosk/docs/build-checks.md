# 构建检查

已检查文件清单和路径，并校验 Python、JSON 和 TOML 文件的语法。源码的模型审查结果见下方。

运行验收请按 README 安装依赖、启动服务并运行项目自带测试。

## 审查结果

本轮源码审查未留下待修复项。

## 运行验收

8 项 Node.js 测试及本机 Chrome 断网点餐、PDF 回退验收通过。实体打印和其他平台待实机验证。 用时 0.2 秒。

    TAP version 13
    # Subtest: 归一化字母和数字桌号，拦截无效输入
    ok 1 - 归一化字母和数字桌号，拦截无效输入
      ---
      duration_ms: 1.919875
      type: 'test'
      ...
    # Subtest: 点击菜品累加数量，更新徽标和总价
    ok 2 - 点击菜品累加数量，更新徽标和总价
      ---
      duration_ms: 0.318584
      type: 'test'
      ...
    # Subtest: 长按编辑数量和备注，保存后关闭且不会误加菜
    ok 3 - 长按编辑数量和备注，保存后关闭且不会误加菜
      ---
      duration_ms: 0.641167
      type: 'test'
      ...
    # Subtest: 保存零数量会移除菜品，空单无法提交
    ok 4 - 保存零数量会移除菜品，空单无法提交
      ---
      duration_ms: 0.308709
      type: 'test'
      ...
    # Subtest: Esc 关闭编辑或取消确认，当前订单仍可提交
    ok 5 - Esc 关闭编辑或取消确认，当前订单仍可提交
      ---
      duration_ms: 0.314542
      type: 'test'
      ...
    # Subtest: 确认只提交一次，保留含四要素的凭证并清空点餐区
    ok 6 - 确认只提交一次，保留含四要素的凭证并清空点餐区
      ---
      duration_ms: 1.739209
      type: 'test'
      ...
    # Subtest: 打印明确失败时下载离线 PDF，渲染真实凭证内容
    ok 7 - 打印明确失败时下载离线 PDF，渲染真实凭证内容
      ---
      duration_ms: 0.987458
      type: 'test'
      ...
    # Subtest: 未触发 beforeprint 时回退 PDF，仍可手动下载
    ok 8 - 未触发 beforeprint 时回退 PDF，仍可手动下载
      ---
      duration_ms: 0.490125
      type: 'test'
      ...
    1..8
    # tests 8
    # suites 0
    # pass 8
    # fail 0
    # cancelled 0
    # skipped 0
    # todo 0
    # duration_ms 14.207458
    
    Chrome 断网验收：桌号 A01、加 4 道菜、长按编辑数量与备注、提交并下载 PDF。已打开 PDF 检查四要素。
