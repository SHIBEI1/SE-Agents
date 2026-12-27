# 构建检查

已检查文件清单和路径，并校验 Python、JSON 和 TOML 文件的语法。源码的模型审查结果见下方。

运行验收请按 README 安装依赖、启动服务并运行项目自带测试。

## 审查结果

- [建议] routes/auth_routes.py：同路径下存在方法不匹配缺陷：`handle_api_request` 在 `/api/logout`、`/api/register`、`/api/login`、`/api/me` 上命中 `_EXACT_ROUTES` 后，若 `route_map.get(method.upper())` 为 `None` 则直接返回 `None`，但 `handle` 收到的是 `full_path`（含查询串）而 `_EXACT_ROUTES` 是精确字符串键，例如 `/api/me?x=1` 会查不到路由，落到汇总模块 `_API_METHODS` 也只返回 404 而非应处理的 200/401；更重要的是 `/api/logout` 收到 GET 时，本该由汇总模块返回 405，但 `_method_not_allowed` 中允许方法表把 `/api/logout` 映射为 `{"POST":"POST"}`，正常；然而 `/api/login` 的 `handle_api_request` 返回 `None` 后，汇总层返回 405，行为与契约尚可。真正可定位的错误是：对 `/api/me/registrations`，auth_routes 的精确匹配不含该路径，返回 None 后由 registration_routes 处理，没问题。但 `_handle_me` 未校验请求体无影响。需要核对的是 `handle` 收到的路径带查询串，`_EXACT_ROUTES.get(pure_path)` 无法匹配 `/api/me?foo=bar`，导致 404。触发条件：任何认证接口带任意查询串（如浏览器缓存参数）即失败，错误结果为 404 而非契约响应。修复应先用 `_strip_query` 后再匹配。
- [建议] routes/admin_routes.py：`_COLLECTION_RE` 与 `_DETAIL_RE` 分别允许尾部斜杠，但 `handle` 对任意非 GET 方法直接返回 403，不区分资源是否存在。对于不存在的管理员路径（例如 `POST /api/admin/activities/999999`），按要求应返回 404 或至少不在无资源时返回 403；但更严重的可定位缺陷是：`_DETAIL_RE` 仅匹配纯数字 `(\d+)`，而 `admin_service.get_activity_detail` 在 `activity_id` 不存在时返回 404，行为一致。真正的问题是 `handle` 在非 GET 请求时，对 `/api/admin/activities/abc`（非数字）不匹配任何正则，返回 None 落到汇总模块 `_API_METHODS`，其中 `^\d+` 也不匹配，于是返回 404 而非 403/405；这属于管理路径上越权写请求的错误码不一致，但影响有限。此处更适合核实的阻断点：管理员的写路径校验完全依赖方法为“非 GET”，但 `PUT /api/activities/{id}` 由 activity_routes 先于 admin_routes 分发（routes/__init__.py 中 activity_routes 排在 admin_routes 之前）。管理员调用 `PUT /api/activities/{id}` 时路由进入 activity_routes.update_activity，服务层应返回 403；需要确认 activity_service.update_activity 对管理员是否返回 403。若服务层校验角色为 club_leader，则返回 403 符合契约。因此本文件本身未见阻断缺陷，但非 GET 且路径不存在时返回 403 而非 404 是契约不一致，列为 minor。
- [建议] routes/page_routes.py：`_require_page_role` 对 `/activities` 使用 `("student",)` 白名单，负责人和管理员访问 `/activities` 页面得到 403；但共享契约 `pages` 中 `/activities` 页面的 `api` 字段标注“GET /api/activities/published”，且接口契约中该接口角色为“学生（其他角色可读）”。前端约定仅说“管理员访问 `/leader/*` 页面由服务端 403”，并未规定 `/activities` 对负责人/管理员返回 403。更关键的是 `GET /api/activities/published` 契约允许任何已登录角色读取，因此把 `/activities` 页面限制为仅 student 会让负责人/管理员无法在页面层使用已允许的只读接口，与“其他角色可读”的接口约定产生可观察不一致；并且页面 403 阻止了学生页的只读浏览能力。需确认：验收 checks 中只要求未登录访问 `/leader/activities` 302，未对 `/activities` 做角色限制验证；但前端导航 `nav.js` 按角色渲染，负责人可能被引导至 `/activities` 却得到 403。建议将页面允许角色放宽为所有已登录角色，或让导航不展示该入口。
- 连续两轮没有增加已通过的测试或 HTTP 检查，停止修复。

## 运行验收

学生登录后报名已发布活动：期望 HTTP 201，实际 403（响应：{"ok":false,"error":{"code":"403 FORBIDDEN","message":"当前角色无权执行该操作"}}） 用时 24.9 秒。

### 冷启动与浏览器验收

```json
{
  "cold_start": {
    "directory": "C:\\Users\\Fanhu\\Desktop\\软件工程\\se-agents-check-5210ff8cc3e3",
    "startup_command": "python3 ./app.py",
    "tests": [
      "tests/test_validation.py",
      "tests/test_registration.py",
      "tests/test_acceptance_e2e.py",
      "tests/test_http_pages.py"
    ],
    "sha256": {
      "db.py": "818f337c83d3ed1a06c040f91c1942357bd93ba152cc5c82c0f1405f8bcfc68c",
      "schema.sql": "f59c0cf1cef3d7cd8dd195fcd2612f7dd801601dabc902f48b6fc6457204b89b",
      "security.py": "eddea16150e1b6b8433da34f2677811ee539b2259e4f07c64fd44d2a6b62ad2b",
      "validation.py": "4585a85672be4b7b87d848b3fcea9ed8042eb7c1540324710eedcaf80f79b05e",
      "services/__init__.py": "6654103b01dfc6ccc974225037f973ddc9a78d118d5a61c06e3dc22e70e68096",
      "services/auth_service.py": "961014724b71f27cd90b11304f1b04f742b8868f0957e0dbeaf3b59245cf101b",
      "services/activity_service.py": "3c25de56a72cc72cbd8f60e8879e5a647975ac0c3666096131259e8660532937",
      "services/registration_service.py": "4f8d6287131c0c977b4be1d94426c82f1dc231961bb1bf26b4d943997960f299",
      "services/roster_service.py": "0cbf0421fbacad541fcd5ba5c1b1bce811a14626d20b6cb2a02aa3c42d5b4741",
      "services/admin_service.py": "36424d7113df32680791742e6d82412353ab0215578fd1d927843cb2519cdb36",
      "routes/auth_routes.py": "a6ebe1b60efce36181022663381f52ea977469ac96844492432cdd373b62e124",
      "routes/activity_routes.py": "5cf1489264b75a6ead89373bf1528ba8c4939b9327d6a7007caa49ecee30ad11",
      "routes/registration_routes.py": "15276f1c3a0dc65872ee6751f3bc29b6ecd8944b9b853605c12f70194e7e154a",
      "routes/roster_routes.py": "43040f5bfc17a9a8771730284c2e02d4a58298d395396ef579a91750a39c001b",
      "routes/admin_routes.py": "c38ea676e51f706d8c9abcb96650b4a87b4e5610ed27e204b7a9651fcc3fd26e",
      "routes/page_routes.py": "7febec99c11d4588eb5035a5e469c2d25434d72c7a22466835edd8d0c113349a",
      "routes/__init__.py": "e3545964f095a29fd256c51009e1e05b955cb27ee53ec24516979c49a2a3d391",
      "app.py": "dc2c33a033efb58575dce6f3f2d1a945b8aa080a3202dd7b40b69dfcf17a9873",
      "scripts/seed_demo.py": "80b3ff5d716ea2ac91978f842cd3a8ff0b89ccfb4d7341af5dd068478694afd9",
      "templates/index.html": "748cd87569404682dce8825784734077db3076a2a548dd70a5a9483e3c552b52",
      "templates/login.html": "4879aef614ea444108f1a4f26b08e38c894eac75d702365aaf8f60623c5e350e",
      "templates/activities.html": "1c788bbe84a44e91cf406df74f2ee20f9b5e64f79cb08d774ae1011c4d2f16f3",
      "templates/leader_activities.html": "c7c21a538e2f36446e36be7bbcc1323ac6657cbfc6910b867fb31f0452421f42",
      "templates/roster.html": "619f1bbd9cd460953207228f0a859dc231373c24f4904732252a4e4442dc5780",
      "templates/admin_activities.html": "553dc17aad6442cea83f52f4113209363b592652c5ca188d3752d4992878303f",
      "templates/admin_activity_detail.html": "9940c9ae4362bf210be9aad4874de8477d0d8cad007a7264a1b71558d4a993c0",
      "static/styles.css": "21eaa1c753372442fdfe877175064a7174e9ee605c1f850edf2815327e8574f2",
      "static/api.js": "04ea4cec7d39a4317e2860f1358f05304d9e920a24e1cceb8d2ed7dae77ca53f",
      "static/nav.js": "6d6d2eb5b892461725a123db299d6926c7f6f4338855c2bc966201583af8c179",
      "static/login.js": "ea319a3612bdfd7ae3cc6df223f195cd75d0d1b192376ffbd4ad5139cdba210c",
      "static/student.js": "96e24578b85f3555c74820a7e62053d8ce1f9342fdd9113c5710081afcf93465",
      "static/leader.js": "437c4dc89cc47e6d7422b1be0c31a275c89810eb8d9fa82cb8a2f5f259bdb0de",
      "static/roster_print.css": "11ce13a02c0ada467ed3856e32e370927dfc8ef67ed3399023c1c0cbb10e4f65",
      "static/roster.js": "1c46de726b676383096723150aecbb2c1ba7da18ae0b405f6ae183a207511faf",
      "static/admin.js": "e02265baa0c00da5251f7ad6f6b4197c9f9de5611b6168e7cdaa48f1a8e5104b",
      "tests/test_validation.py": "aa1809c09983a8435b78c819575606a17bc46e1f8d14667458dcc25c0703e0bb",
      "tests/test_registration.py": "91f7e9b93908c856b4aef3dd2973f63d12556081f4cdfbcc314f3603c47638ea",
      "tests/test_acceptance_e2e.py": "6aa09c26ce3a4ad6b3c4ac9f96cd333cd68043347afc4ca4189964251178d481",
      "tests/test_http_pages.py": "604652be36f79c109c078e2d06d976f951fcd5a64a544131b4fbab89418e819f",
      "README.md": "f489a3dc09689345949e50f85d8babf7d33b92ddb8721ed864240b249630a29a",
      "docs/project-contract.json": "d23048f4dee1f27dbd5c362bcc3716c2819d8eb8525feec7ac20c3cdf3a75505"
    },
    "snapshot_sha256": "5ade57e760b20cbfaab5416e093bd9f8209c0a44c16e382251335195d6b421ee"
  },
  "browser_smoke": {
    "status": "skipped",
    "reason": "未执行浏览器验收"
  },
  "persistence_check": {
    "status": "skipped",
    "reason": "无写入后查询步骤"
  },
  "test_metrics": {
    "passed": 94,
    "failed": 0,
    "skipped": 0
  }
}
```

    test_api_error_payload_contains_outer_ok_false (test_validation.ErrorCodeTableTests.test_api_error_payload_contains_outer_ok_false) ... ok
    test_api_error_payload_without_fields (test_validation.ErrorCodeTableTests.test_api_error_payload_without_fields) ... ok
    test_error_codes_cover_required_statuses (test_validation.ErrorCodeTableTests.test_error_codes_cover_required_statuses) ... ok
    test_error_response_does_not_double_wrap (test_validation.ErrorCodeTableTests.test_error_response_does_not_double_wrap) ... ok
    test_json_bytes_keeps_chinese (test_validation.ErrorCodeTableTests.test_json_bytes_keeps_chinese) ... ok
    test_json_response_headers_are_tuple_list_without_content_length (test_validation.ErrorCodeTableTests.test_json_response_headers_are_tuple_list_without_content_length) ... ok
    test_ok_payload_envelope (test_validation.ErrorCodeTableTests.test_ok_payload_envelope) ... ok
    test_parse_iso_datetime_accepts_supported_forms (test_validation.FieldValidationTests.test_parse_iso_datetime_accepts_supported_forms) ... ok
    test_parse_iso_datetime_rejects_invalid (test_validation.FieldValidationTests.test_parse_iso_datetime_rejects_invalid) ... ok
    test_validate_activity_payload_field_errors (test_validation.FieldValidationTests.test_validate_activity_payload_field_errors) ... ok
    test_validate_activity_payload_success_normalizes_time (test_validation.FieldValidationTests.test_validate_activity_payload_success_normalizes_time) ... ok
    test_validate_display_name_rules (test_validation.FieldValidationTests.test_validate_display_name_rules) ... ok
    test_validate_login_payload_required_fields (test_validation.FieldValidationTests.test_validate_login_payload_required_fields) ... ok
    test_validate_password_rules (test_validation.FieldValidationTests.test_validate_password_rules) ... ok
    test_validate_register_payload_collects_all_fields (test_validation.FieldValidationTests.test_validate_register_payload_collects_all_fields) ... ok
    test_validate_register_payload_requires_object (test_validation.FieldValidationTests.test_validate_register_payload_requires_object) ... ok
    test_validate_register_payload_success (test_validation.FieldValidationTests.test_validate_register_payload_success) ... ok
    test_validate_role_rules (test_validation.FieldValidationTests.test_validate_role_rules) ... ok
    test_validate_username_rules (test_validation.FieldValidationTests.test_validate_username_rules) ... ok
    test_hash_and_verify_round_trip (test_validation.PasswordHashTests.test_hash_and_verify_round_trip) ... ok
    test_hash_contains_no_plaintext (test_validation.PasswordHashTests.test_hash_contains_no_plaintext) ... ok
    test_hash_password_rejects_empty (test_validation.PasswordHashTests.test_hash_password_rejects_empty) ... ok
    test_hash_uses_random_salt (test_validation.PasswordHashTests.test_hash_uses_random_salt) ... ok
    test_verify_rejects_malformed_or_empty (test_validation.PasswordHashTests.test_verify_rejects_malformed_or_empty) ... ok
    test_as_text_strips_or_ret
    ...
     (test_registration.RegistrationRejectionTests.test_published_list_requires_login) ... ok
    test_register_draft_activity_rejected (test_registration.RegistrationRejectionTests.test_register_draft_activity_rejected) ... ok
    test_register_invalid_activity_id_returns_validation (test_registration.RegistrationRejectionTests.test_register_invalid_activity_id_returns_validation) ... ok
    test_register_missing_activity_returns_not_found (test_registration.RegistrationRejectionTests.test_register_missing_activity_returns_not_found) ... ok
    test_register_requires_login (test_registration.RegistrationRejectionTests.test_register_requires_login) ... ok
    test_load_session_rejects_unknown (test_registration.SessionLookupTests.test_load_session_rejects_unknown) ... ok
    test_load_session_returns_active_user (test_registration.SessionLookupTests.test_load_session_returns_active_user) ... ok
    test_register_returns_503_when_write_lock_held (test_registration.WriteLockTimeoutTests.test_register_returns_503_when_write_lock_held) ... ok
    test_register_succeeds_after_lock_released (test_registration.WriteLockTimeoutTests.test_register_succeeds_after_lock_released) ... ok
    test_create_edit_publish_and_visibility (test_acceptance_e2e.ActivityLifecycleTests.test_create_edit_publish_and_visibility) ... ok
    test_non_owner_cannot_edit_or_publish (test_acceptance_e2e.ActivityLifecycleTests.test_non_owner_cannot_edit_or_publish) ... ok
    test_admin_cannot_open_leader_pages (test_acceptance_e2e.AdminReadOnlyTests.test_admin_cannot_open_leader_pages) ... ok
    test_admin_summary_and_role_boundaries (test_acceptance_e2e.AdminReadOnlyTests.test_admin_summary_and_role_boundaries) ... ok
    test_protected_page_redirects_unauthenticated (test_acceptance_e2e.RegistrationAndLoginTests.test_protected_page_redirects_unauthenticated) ... ok
    test_register_login_me_and_logout (test_acceptance_e2e.RegistrationAndLoginTests.test_register_login_me_and_logout) ... ok
    test_register_draft_and_missing_activity_rejected (test_acceptance_e2e.RegistrationFlowTests.test_register_draft_and_missing_activity_rejected) ... ok
    test_register_duplicate_and_role_boundaries (test_acceptance_e2e.RegistrationFlowTests.test_register_duplicate_and_role_boundaries) ... ok
    test_empty_roster_returns_empty_items (test_acceptance_e2e.RosterAndPrintTests.test_empty_roster_returns_empty_items) ... ok
    test_print_page_contains_activity_name_and_filtered_roster (test_acceptance_e2e.RosterAndPrintTests.test_print_page_contains_activity_name_and_filtered_roster) ... ok
    test_print_page_rejects_student_and_admin (test_acceptance_e2e.RosterAndPrintTests.test_print_page_rejects_student_and_admin) ... ok
    test_roster_requires_owner_and_filters (test_acceptance_e2e.RosterAndPrintTests.test_roster_requires_owner_and_filters) ... ok
    test_admin_cannot_create_activity (test_http_pages.HttpSmokeTest.test_admin_cannot_create_activity) ... ok
    test_admin_summary_requires_admin_role (test_http_pages.HttpSmokeTest.test_admin_summary_requires_admin_role) ... ok
    test_duplicate_username_returns_conflict (test_http_pages.HttpSmokeTest.test_duplicate_username_returns_conflict) ... ok
    test_index_page_contains_role_and_admin_entries (test_http_pages.HttpSmokeTest.test_index_page_contains_role_and_admin_entries) ... ok
    test_login_page_contains_forms (test_http_pages.HttpSmokeTest.test_login_page_contains_forms) ... ok
    test_login_with_wrong_password_returns_401_without_cookie (test_http_pages.HttpSmokeTest.test_login_with_wrong_password_returns_401_without_cookie) ... ok
    test_logout_invalidates_session (test_http_pages.HttpSmokeTest.test_logout_invalidates_session) ... ok
    test_malformed_json_body_returns_400 (test_http_pages.HttpSmokeTest.test_malformed_json_body_returns_400) ... ok
    test_me_requires_authentication (test_http_pages.HttpSmokeTest.test_me_requires_authentication) ... ok
    test_protected_page_redirects_unauthenticated (test_http_pages.HttpSmokeTest.test_protected_page_redirects_unauthenticated) ... ok
    test_register_login_and_session_cookie (test_http_pages.HttpSmokeTest.test_register_login_and_session_cookie) ... ok
    test_register_validation_returns_422_with_fields (test_http_pages.HttpSmokeTest.test_register_validation_returns_422_with_fields) ... ok
    test_response_contains_content_length (test_http_pages.HttpSmokeTest.test_response_contains_content_length) ... ok
    test_static_path_traversal_rejected (test_http_pages.HttpSmokeTest.test_static_path_traversal_rejected) ... ok
    test_static_stylesheet_is_served (test_http_pages.HttpSmokeTest.test_static_stylesheet_is_served) ... ok
    test_unknown_api_route_returns_404_envelope (test_http_pages.HttpSmokeTest.test_unknown_api_route_returns_404_envelope) ... ok
    test_wrong_method_returns_405_envelope (test_http_pages.HttpSmokeTest.test_wrong_method_returns_405_envelope) ... ok
    
    ----------------------------------------------------------------------
    Ran 94 tests in 23.067s
    
    OK
    SE_AGENTS_TEST_SUMMARY {"passed": 94, "failed": 0, "skipped": 0}
    
    按 README 启动：python3 ./app.py
    
    验收环境通过 HOST、PORT 和 DB_PATH 指定监听地址、端口和独立数据库。
    
    通过：首页可访问并含三类角色与后台入口
    
    通过：学生页未登录访问受保护页面跳转登录
    
    通过：注册社团负责人账号
    
    通过：负责人登录写入会话 Cookie
    
    通过：负责人创建草稿活动
    
    通过：负责人编辑本人活动
    
    通过：负责人发布活动
    
    通过：学生注册并登录
    
    SQLite: C:\Users\Fanhu\Desktop\软件工程\se-agents-check-5210ff8cc3e3\acceptance.sqlite
    Serving on http://127.0.0.1:13009
    127.0.0.1 GET / -> 200
    127.0.0.1 GET /leader/activities -> 302
    127.0.0.1 POST /api/register -> 201
    127.0.0.1 POST /api/login -> 200
    127.0.0.1 POST /api/activities -> 201
    127.0.0.1 PUT /api/activities/1 -> 200
    127.0.0.1 POST /api/activities/1/publish -> 200
    127.0.0.1 POST /api/register -> 201
    127.0.0.1 POST /api/activities/1/registrations -> 403
    
    学生登录后报名已发布活动：期望 HTTP 201，实际 403（响应：{"ok":false,"error":{"code":"403 FORBIDDEN","message":"当前角色无权执行该操作"}}）
