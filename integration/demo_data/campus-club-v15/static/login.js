/* static/login.js — 登录注册页交互：注册/登录/角色跳转/字段错误展示
   依赖：/static/api.js（全局 CampusApi）
   约束：与 templates/login.html 的 DOM ID 严格对齐；401 不自动跳转；422 逐字段渲染 error.fields。 */
(function (global) {
  'use strict';

  var Api = global.CampusApi;
  if (!Api) { return; }

  var ROLE_LANDING = {
    student: '/activities',
    club_leader: '/leader/activities',
    admin: '/admin/activities'
  };

  var ROLE_LABELS = {
    student: '学生',
    club_leader: '社团负责人',
    admin: '学校管理员'
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function landingFor(role) {
    return ROLE_LANDING[role] || '/activities';
  }

  function setSubmitting(button, busy, busyText, idleText) {
    if (!button) { return; }
    button.disabled = !!busy;
    button.setAttribute('aria-busy', busy ? 'true' : 'false');
    button.textContent = busy ? busyText : idleText;
  }

  function readText(input) {
    return input && typeof input.value === 'string' ? input.value.trim() : '';
  }

  /** 当用户修正输入时清空对应错误提示区。 */
  function bindClearOnInput(form, errorBox) {
    if (!form || !errorBox) { return; }
    form.addEventListener('input', function () {
      if (!errorBox.hidden) { Api.clearError(errorBox); }
    });
    form.addEventListener('change', function () {
      if (!errorBox.hidden) { Api.clearError(errorBox); }
    });
  }

  function handleLoginSubmit(event) {
    event.preventDefault();
    var form = byId('login-form');
    var errorBox = byId('login-errors');
    var button = byId('btn-login');
    if (!form || !button) { return; }

    var username = readText(byId('login-username'));
    var passwordInput = byId('login-password');
    var password = passwordInput && typeof passwordInput.value === 'string' ? passwordInput.value : '';

    Api.clearError(errorBox);

    var localFields = {};
    if (!username) { localFields.username = '请输入用户名（3-32 位字符）'; }
    if (!password) { localFields.password = '请输入密码（至少 6 位）'; }
    if (Object.keys(localFields).length > 0) {
      Api.renderError(errorBox, { code: '422 VALIDATION_ERROR', message: '请先补全必填信息', fields: localFields });
      return;
    }

    setSubmitting(button, true, '登录中…', '登录');

    Api.post('/api/login', { username: username, password: password }).then(function (data) {
      var user = data && typeof data === 'object' ? data : {};
      var role = user.role;
      Api.showToast('登录成功，正在进入' + (ROLE_LABELS[role] || '用户') + '视图…', 'success');
      global.location.href = landingFor(role);
    }).catch(function (err) {
      Api.renderError(errorBox, err);
      Api.showToast(Api.describeError(err), 'error');
      setSubmitting(button, false, '登录中…', '登录');
    });
  }

  function handleRegisterSubmit(event) {
    event.preventDefault();
    var form = byId('register-form');
    var errorBox = byId('register-errors');
    var button = byId('btn-register');
    if (!form || !button) { return; }

    var username = readText(byId('reg-username'));
    var passwordInput = byId('reg-password');
    var password = passwordInput && typeof passwordInput.value === 'string' ? passwordInput.value : '';
    var displayName = readText(byId('reg-display-name'));
    var roleSelect = byId('reg-role');
    var role = roleSelect && typeof roleSelect.value === 'string' ? roleSelect.value : '';

    Api.clearError(errorBox);

    var localFields = {};
    if (!username) { localFields.username = '请输入用户名（3-32 位字符）'; }
    else if (username.length < 3 || username.length > 32) { localFields.username = '用户名长度需为 3-32 位字符'; }
    if (!password) { localFields.password = '请输入密码（至少 6 位）'; }
    else if (password.length < 6) { localFields.password = '密码长度至少 6 位'; }
    if (!displayName) { localFields.display_name = '请输入显示姓名'; }
    else if (displayName.length > 64) { localFields.display_name = '显示姓名最长 64 位'; }
    if (!role) { localFields.role = '请选择角色'; }
    if (Object.keys(localFields).length > 0) {
      Api.renderError(errorBox, { code: '422 VALIDATION_ERROR', message: '请先修正以下字段', fields: localFields });
      return;
    }

    setSubmitting(button, true, '注册中…', '注册');

    Api.post('/api/register', {
      username: username,
      password: password,
      display_name: displayName,
      role: role
    }).then(function (data) {
      var user = data && typeof data === 'object' ? data : {};
      Api.showToast('注册成功，请使用新账号登录', 'success');
      var loginUsername = byId('login-username');
      var loginPassword = byId('login-password');
      if (loginUsername) { loginUsername.value = user.username || username; }
      if (loginPassword) { loginPassword.value = ''; loginPassword.focus(); }
      form.reset();
      setSubmitting(button, false, '注册中…', '注册');
    }).catch(function (err) {
      Api.renderError(errorBox, err);
      Api.showToast(Api.describeError(err), 'error');
      setSubmitting(button, false, '注册中…', '注册');
    });
  }

  function boot() {
    var loginForm = byId('login-form');
    var registerForm = byId('register-form');
    var loginErrors = byId('login-errors');
    var registerErrors = byId('register-errors');

    if (loginForm) {
      loginForm.addEventListener('submit', handleLoginSubmit);
      bindClearOnInput(loginForm, loginErrors);
    }
    if (registerForm) {
      registerForm.addEventListener('submit', handleRegisterSubmit);
      bindClearOnInput(registerForm, registerErrors);
    }

    // 若已登录则直接进入对应角色视图（GET /api/me 返回 401 时静默忽略）
    Api.get('/api/me').then(function (data) {
      var user = data && typeof data === 'object' ? data : {};
      if (user && user.role) {
        global.location.href = landingFor(user.role);
      }
    }).catch(function () {
      /* 未登录属正常状态，保持表单可见 */
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})(window);
