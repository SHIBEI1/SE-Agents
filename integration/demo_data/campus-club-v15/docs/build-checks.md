# 构建检查

已检查文件清单和路径，并校验 Python、JSON 和 TOML 文件的语法。源码的模型审查结果见下方。

运行验收请按 README 安装依赖、启动服务并运行项目自带测试。

## 审查结果

- 连续两轮没有增加已通过的测试或 HTTP 检查，停止修复。

## 运行验收

管理员登录：期望 HTTP 200，实际 401（响应：{"ok": false, "error": {"code": "401 UNAUTHENTICATED", "message": "用户名或密码错误"}}） 用时 47.5 秒。

### 冷启动与浏览器验收

```json
{
  "cold_start": {
    "directory": "C:\\Users\\Fanhu\\Desktop\\软件工程\\se-agents-check-874a95957cdb",
    "startup_command": "python3 ./app.py",
    "tests": [
      "tests/test_validation.py",
      "tests/test_auth_activity.py",
      "tests/test_registration_role.py",
      "tests/test_acceptance_e2e.py"
    ],
    "sha256": {
      "db.py": "b510ae9d0e45e61579a3299ada7e02e7f758dab7d83accfa8dfa6d0103000f3e",
      "schema.sql": "0b05116787b1f0311fd6ca11ecf21fe91e387251cb45ce228dbe2f3919489692",
      "security.py": "68727e5745a565598db065240b14facf245af7acd4b3fa86c91ade39cc47445d",
      "validation.py": "408744c3c9562c72f17b15b4c54052cbb40de1a86223d85607d4c0a53ef7743e",
      "session.py": "888da4ef050ffa32a7e9eb030b12225ac8ce7f5a94aff8028497dc99f8df09d4",
      "auth_service.py": "7b5943d7ad6493c770e10815a3e45c62911a748ab1e7b1b5f414338220c5cb77",
      "activity_service.py": "7eb62fc4717ed3c89c86b19d78e88e7521588e9809607601e22fadaf36253e80",
      "registration_service.py": "7122e080cf9523be8d6539fda4e763f7ce040b5153fcf94532b8c95b4c9d6699",
      "roster_service.py": "b641d4f10696a543c638b4a6b17060b0eb58f3ff33e6e235f15a04439f849a10",
      "admin_service.py": "202ca47cb138678f0296f53820513fd6eadc13be0e332fc49549ba9afb9150b9",
      "pages.py": "4000d86bdec8558ad3995a62f4120200d0e607654ee237e6b336b1914f6309cd",
      "routes_auth.py": "8f4a830e6e343cc25afb722c93d8720c17910206e1cc2b5c451d105c32328c48",
      "routes_activities.py": "bc0d622b93d0c7eefb2fa070e005055d7fd2195913d6622218375cf7ab3218a4",
      "routes_student.py": "80ce49a39dbb09bce2c678e2dd930e3b996da57349a8fe4f451dddf4e2a296f2",
      "routes_roster.py": "0438c6e932b894a7dc96a36305c84f80c09a4361ac4de325d54ca1a3a935eced",
      "routes_admin.py": "0249e5e51190787b483924fa8f0cf1a3ea58f1c0a3edd26cbfeb8b1774e771e7",
      "app.py": "e89bb7c04a38711c10b76730d539270a25a19194d940965898e49215d9621301",
      "scripts/seed_demo.py": "8c374aa5a8feb346ed1af65bb4ec3306e694d9dcaed133d75900a988091fc1e3",
      "templates/index.html": "3a345b5a2fd4218a611e52fb79cc270f8ef42865524481683e7c0a4cc6f9a57c",
      "templates/login.html": "2e08936a2d24f4272614ab6f9a0bd3323b7ed75396e70dbbe85ee8af1de6e871",
      "templates/activities.html": "b89fb3cee2cea6795367e1e1f4c7f02822bfe46b5bd3a046ab386ef72c028522",
      "templates/leader_activities.html": "3143053663a43a15aff799b26bd8f62b6cf78e0f7b8f89cf57982e1a84be13a0",
      "templates/leader_roster.html": "e7d4609042eead505dd820ac8a1a33badb4d1a38434757a1589fa590239fd57b",
      "templates/admin_login.html": "c2fdbd5928015b6a2407dc3e60880de3969c56e749e28c68c865df58d090ed8f",
      "templates/admin_activities.html": "bc8b4a78ef8a53a69b632b709ca0ee6eeac2b2d4639de6f3486d91f8dabe4e45",
      "templates/admin_activity_detail.html": "5c25a6ae76d2653c6aa54ae13eb9db1d3d20eb95f04b193edcd5fa3c4060cd52",
      "static/styles.css": "f6b3641cc0f7ce94e35985f8a1583f4a17f117121dbdbf743f6dbc1341541ec4",
      "static/roster_print.css": "031489250fb28a30d3ae1cf7a918f49e94ad016f7883d5694fb39b0791d2f1c7",
      "static/api.js": "47d117c5198b0930e04d8984be9dd93f87608e3321bbc9a7b4ec3bc967174896",
      "static/login.js": "7490fd620f48abde787c19dc15b36c5ff8d466fea09c1b395dcd782d2be3a7c9",
      "static/activities.js": "ee646e27074b492ea790abfd8fa206fc61b294ff540ef95037f97bd93ef74da8",
      "static/leader_activities.js": "cd80cde674704f96eb98e57a8741c46a849510d7054bbbb602457d43a431bbcc",
      "static/roster.js": "8ef1e00fbbccc5e91e9c3816d2d69b6c56d2b66dffac02c4095b5dbcb606c20a",
      "static/roster_print.js": "47324c0e661b3840405649c010d6fa0edd9fcb98212cc2a1af6b155ef08b903a",
      "static/admin_activities.js": "e40af34eb312ef86818ed732cd935eb0293a1277cd979326b31dd16219d1d22b",
      "tests/test_validation.py": "7a6c9a94e02defcf45bd0d7ff787d4a7a2507225615a158d60355d56f99007f3",
      "tests/test_auth_activity.py": "2e03adb146cb64d837c3ddb47aa2ded07647b71a6192d075fd6721aa005f4959",
      "tests/test_registration_role.py": "debe59dca76765b74893a8f131bf72a8652b74beb7098e6d04913b9ef6d9d48c",
      "tests/test_acceptance_e2e.py": "a4fc748f788c411cda1642eb605456e83b33db9c3fe90e7476bb6622186d4077",
      "docs/acceptance-checklist.md": "6b2fc97a73fff0f1cecc418e8d3bf0cd494c26bf3a41b44bfca86a0021f18c38",
      "README.md": "e58851042f27b5f50436751ecc5aab5c7b9629c1884471b36b714ced689f5d30",
      "docs/project-contract.json": "8e3110ed0409d723f0f9dc51fd377378c2aed064fbf02ec6b61f2c7af30134ad"
    },
    "snapshot_sha256": "a4615358ea7d54b9950f8c5279b9e3f5da473ef83e1cff59097baa8b3f2c2daf"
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
    "passed": 89,
    "failed": 0,
    "skipped": 0
  }
}
```

    test_accepts_positive_digits (test_validation.ActivityIdParsingTests.test_accepts_positive_digits) ... ok
    test_rejects_invalid_values (test_validation.ActivityIdParsingTests.test_rejects_invalid_values) ... ok
    test_each_required_field_reports_error (test_validation.ActivityPayloadValidationTests.test_each_required_field_reports_error) ... ok
    test_multiple_errors_collected_together (test_validation.ActivityPayloadValidationTests.test_multiple_errors_collected_together) ... ok
    test_non_dict_body_reported (test_validation.ActivityPayloadValidationTests.test_non_dict_body_reported) ... ok
    test_overlong_field_reported (test_validation.ActivityPayloadValidationTests.test_overlong_field_reported) ... ok
    test_plain_date_starts_at_reported (test_validation.ActivityPayloadValidationTests.test_plain_date_starts_at_reported) ... ok
    test_valid_payload_cleaned (test_validation.ActivityPayloadValidationTests.test_valid_payload_cleaned) ... ok
    test_extract_session_id_keeps_first_and_trims (test_validation.CookieParseTests.test_extract_session_id_keeps_first_and_trims) ... ok
    test_extract_session_id_missing (test_validation.CookieParseTests.test_extract_session_id_missing) ... ok
    test_parse_cookie_header_basic (test_validation.CookieParseTests.test_parse_cookie_header_basic) ... ok
    test_parse_cookie_header_empty (test_validation.CookieParseTests.test_parse_cookie_header_empty) ... ok
    test_parse_cookie_header_quoted_and_invalid (test_validation.CookieParseTests.test_parse_cookie_header_quoted_and_invalid) ... ok
    test_hash_format_and_random_salt (test_validation.PasswordHashTests.test_hash_format_and_random_salt) ... ok
    test_hash_rejects_empty_password (test_validation.PasswordHashTests.test_hash_rejects_empty_password) ... ok
    test_verify_accepts_correct_and_rejects_wrong (test_validation.PasswordHashTests.test_verify_accepts_correct_and_rejects_wrong) ... ok
    test_verify_rejects_malformed_hash (test_validation.PasswordHashTests.test_verify_rejects_malformed_hash) ... ok
    test_build_validation_error_payload (test_validation.RegisterAndLoginValidationTests.test_build_validation_error_payload) ... ok
    test_login_missing_and_non_dict (test_validation.RegisterAndLoginValidationTests.test_login_missing_and_non_dict) ... ok
    test_merge_and_filter_helpers (test_validation.RegisterAndLoginValidationTests.test_merge_and_filter_helpers) ... ok
    test_register_rejects_short_password_and_bad_role (test_validation.RegisterAndLoginValidationTests.test_register_rejects_short_password_and_bad_role) ... ok
    test_register_reports_missing_fields (test_validation.RegisterAndLoginValidationTests.test_register_reports_missing_fields) ... ok
    test_register_valid (test_validation.RegisterAndLoginValidationTests.test_register_valid) ... ok
    test_build_session_cookie_flags (test_validation.SessionTtlTests.test_build_session_cookie_flags) ... ok
    test_delete_session_removes_row (test_validation.SessionTtlTests.test_delete_session_removes_row) ... ok
    test_expired_session_reject
    ...
    test_non_admin_cannot_list_admin_summary (test_auth_activity.RoleBoundaryTests.test_non_admin_cannot_list_admin_summary) ... ok
    test_student_cannot_create_activity (test_auth_activity.RoleBoundaryTests.test_student_cannot_create_activity) ... ok
    test_student_cannot_view_roster (test_auth_activity.RoleBoundaryTests.test_student_cannot_view_roster) ... ok
    test_roster_filters_by_display_name_and_username (test_auth_activity.RosterFilterTests.test_roster_filters_by_display_name_and_username) ... ok
    test_admin_detail_returns_student_summary (test_registration_role.AdminReadonlyBoundaryTests.test_admin_detail_returns_student_summary) ... ok
    test_admin_lists_all_activities_with_registration_count (test_registration_role.AdminReadonlyBoundaryTests.test_admin_lists_all_activities_with_registration_count) ... ok
    test_admin_view_is_readonly_no_writes (test_registration_role.AdminReadonlyBoundaryTests.test_admin_view_is_readonly_no_writes) ... ok
    test_admin_write_paths_return_403_and_data_unchanged (test_registration_role.AdminReadonlyBoundaryTests.test_admin_write_paths_return_403_and_data_unchanged) ... ok
    test_http_admin_list_requires_admin (test_registration_role.AdminReadonlyBoundaryTests.test_http_admin_list_requires_admin) ... ok
    test_non_admin_cannot_read_summary (test_registration_role.AdminReadonlyBoundaryTests.test_non_admin_cannot_read_summary) ... ok
    test_http_register_returns_503_when_locked (test_registration_role.BusyConflictTests.test_http_register_returns_503_when_locked) ... ok
    test_lock_conflict_raises_busy_and_rolls_back (test_registration_role.BusyConflictTests.test_lock_conflict_raises_busy_and_rolls_back) ... ok
    test_concurrent_duplicate_registrations_create_single_row (test_registration_role.ConcurrentRegistrationTests.test_concurrent_duplicate_registrations_create_single_row) ... ok
    test_different_students_both_register (test_registration_role.RegistrationUniquenessTests.test_different_students_both_register) ... ok
    test_my_registrations_lists_only_current_student (test_registration_role.RegistrationUniquenessTests.test_my_registrations_lists_only_current_student) ... ok
    test_non_student_cannot_register (test_registration_role.RegistrationUniquenessTests.test_non_student_cannot_register) ... ok
    test_register_draft_activity_rejected (test_registration_role.RegistrationUniquenessTests.test_register_draft_activity_rejected) ... ok
    test_register_missing_activity_rejected (test_registration_role.RegistrationUniquenessTests.test_register_missing_activity_rejected) ... ok
    test_student_register_then_duplicate_conflict (test_registration_role.RegistrationUniquenessTests.test_student_register_then_duplicate_conflict) ... ok
    test_empty_roster_has_zero_total (test_registration_role.RosterIsolationTests.test_empty_roster_has_zero_total) ... ok
    test_http_roster_returns_401_when_unauthenticated (test_registration_role.RosterIsolationTests.test_http_roster_returns_401_when_unauthenticated) ... ok
    test_http_roster_returns_403_for_student_and_non_owner (test_registration_role.RosterIsolationTests.test_http_roster_returns_403_for_student_and_non_owner) ... ok
    test_other_leader_cannot_view_roster (test_registration_role.RosterIsolationTests.test_other_leader_cannot_view_roster) ... ok
    test_owner_can_view_roster_and_filter (test_registration_role.RosterIsolationTests.test_owner_can_view_roster_and_filter) ... ok
    test_student_and_admin_cannot_view_roster (test_registration_role.RosterIsolationTests.test_student_and_admin_cannot_view_roster) ... ok
    test_admin_direct_leader_pages_forbidden (test_acceptance_e2e.ConcurrentAndBoundaryTests.test_admin_direct_leader_pages_forbidden) ... ok
    test_concurrent_duplicate_registration_single_row (test_acceptance_e2e.ConcurrentAndBoundaryTests.test_concurrent_duplicate_registration_single_row) ... ok
    test_http_register_returns_422_fields_when_missing (test_acceptance_e2e.ConcurrentAndBoundaryTests.test_http_register_returns_422_fields_when_missing) ... ok
    test_list_pages_and_static_assets_served (test_acceptance_e2e.ConcurrentAndBoundaryTests.test_list_pages_and_static_assets_served) ... ok
    test_01_register_login_and_me (test_acceptance_e2e.MustFlowTests.test_01_register_login_and_me) ... ok
    test_02_draft_edit_publish_and_field_errors (test_acceptance_e2e.MustFlowTests.test_02_draft_edit_publish_and_field_errors) ... ok
    test_03_student_visibility_and_registration (test_acceptance_e2e.MustFlowTests.test_03_student_visibility_and_registration) ... ok
    test_04_roster_filter_and_isolation (test_acceptance_e2e.MustFlowTests.test_04_roster_filter_and_isolation) ... ok
    test_05_admin_readonly_summary (test_acceptance_e2e.MustFlowTests.test_05_admin_readonly_summary) ... ok
    test_06_print_view_content_and_time (test_acceptance_e2e.MustFlowTests.test_06_print_view_content_and_time) ... ok
    
    ----------------------------------------------------------------------
    Ran 89 tests in 45.718s
    
    OK
    SE_AGENTS_TEST_SUMMARY {"passed": 89, "failed": 0, "skipped": 0}
    
    按 README 启动：python3 ./app.py
    
    验收环境通过 HOST、PORT 和 DB_PATH 指定监听地址、端口和独立数据库。
    
    通过：首页与后台入口可访问
    
    通过：未登录访问管理员汇总接口返回401
    
    通过：注册社团负责人账号
    
    通过：负责人登录
    
    通过：负责人创建草稿活动
    
    通过：负责人发布活动
    
    通过：注册并登录学生账号
    
    通过：学生登录
    
    通过：学生查看已发布活动
    
    通过：学生报名活动
    
    通过：学生重复报名被拒绝
    
    通过：负责人登录后查看名单并筛选
    
    通过：负责人查看报名名单
    
    校园社团活动管理平台已启动：http://127.0.0.1:6467 ，数据库：C:\Users\Fanhu\Desktop\软件工程\se-agents-check-874a95957cdb\acceptance.sqlite
    [HTTP] "GET / HTTP/1.1" 200 -
    [HTTP] "GET /api/admin/activities HTTP/1.1" 401 -
    [HTTP] "POST /api/register HTTP/1.1" 201 -
    [HTTP] "POST /api/login HTTP/1.1" 200 -
    [HTTP] "POST /api/activities HTTP/1.1" 201 -
    [HTTP] "POST /api/activities/1/publish HTTP/1.1" 200 -
    [HTTP] "POST /api/register HTTP/1.1" 201 -
    [HTTP] "POST /api/login HTTP/1.1" 200 -
    [HTTP] "GET /api/activities/published HTTP/1.1" 200 -
    [HTTP] "POST /api/activities/1/registrations HTTP/1.1" 201 -
    [HTTP] "POST /api/activities/1/registrations HTTP/1.1" 409 -
    [HTTP] "POST /api/login HTTP/1.1" 200 -
    [HTTP] "GET /api/activities/1/registrations?q=%E7%8E%8B HTTP/1.1" 200 -
    [HTTP] "POST /api/login HTTP/1.1" 401 -
    
    管理员登录：期望 HTTP 200，实际 401（响应：{"ok": false, "error": {"code": "401 UNAUTHENTICATED", "message": "用户名或密码错误"}}）
