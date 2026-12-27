/* static/login.js — 登录/注册页交互
 *
 * 职责：
 *  - #login-form 提交 POST /api/login，成功后按角色跳转对应页面
 *  - #register-form 提交 POST /api/register，成功后自动登录并跳转
 *  - 422 时通过 Api.renderError 逐条渲染 error.fields 到 #login-error / #register-error
 *  - 通过 Api 统一封装处理 401/网络异常
 *
 * 依赖：window.Api（static/api.js）
 */
(function (global) {
  'use strict';

  var Api = global.Api;

  var ROLE_HOME = {
    student: '/activities',
    club_leader: '/leader/activities',
    admin: '/admin/activities'
  };

  function byId(id) {
    return document.getElementById(id);
  }

  function setBusy(button, busy, busyText) {
    if (!button) return;
    if (busy) {
      if (!button.dataset.originalText) {
        button.dataset.originalText = button.textContent;
      }
      button.disabled = true;
      if (busyText) button.textContent = busyText;
    } else {
      button.disabled = false;
      if (button.dataset.originalText) {
        button.textContent = button.dataset.originalText;
      }
    }
  }

  function homeForRole(role) {
    return ROLE_HOME[role] || '/';
  }

  function redirectAfterLogin(user) {
    var role = user && user.role;
    global.location.href = homeForRole(role);
  }

  function clearError(el) {
    if (!el) return;
    if (Api && typeof Api.renderError === 'function') {
      Api.renderError(el, null);
    } else {
      el.hidden = true;
      el.textContent = '';
    }
  }

  function showError(el, error) {
    if (!el) return;
    if (Api && typeof Api.renderError === 'function') {
      Api.renderError(el, error);
    } else {
      el.hidden = false;
      el.textContent = (error && error.message) || '操作失败，请重试';
    }
  }

  function renderTopMessage(message, kind) {
    var box = byId('login-page-message');
    if (!box) return;
    if (Api && typeof Api.renderMessage === 'function') {
      Api.renderMessage(box, message, kind || 'info');
      return;
    }
    if (!message) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    box.textContent = message;
  }

  /* ---------------- 登录 ---------------- */

  function handleLoginSubmit(event) {
    event.preventDefault();

    var form = event.currentTarget;
    var errorEl = byId('login-error');
    var submitBtn = byId('login-submit');
    clearError(errorEl);

    var usernameInput = byId('login-username');
    var passwordInput = byId('login-password');
    var username = usernameInput ? usernameInput.value.trim() : '';
    var password = passwordInput ? passwordInput.value : '';

    // 轻量前端预校验，最终以服务端校验为准
    var localFields = {};
    if (!username) {
      localFields.username = '请输入用户名';
    }
    if (!password) {
      localFields.password = '请输入密码';
    }
    if (Object.keys(localFields).length > 0) {
      showError(errorEl, {
        code: 'VALIDATION_ERROR',
        message: '请检查填写内容',
        fields: localFields
      });
      return;
    }

    setBusy(submitBtn, true, '登录中…');
    Api.post('/api/login', { username: username, password: password }, { redirectOn401: false })
      .then(function (res) {
        setBusy(submitBtn, false);
        if (!res.ok) {
          showError(errorEl, res.error);
          return;
        }
        var user = res.data || {};
        renderTopMessage('登录成功，正在进入「' + (user.display_name || user.username || '') + '」的界面…', 'success');
        redirectAfterLogin(user);
      })
      .catch(function () {
        setBusy(submitBtn, false);
        showError(errorEl, { message: '网络异常，请稍后重试' });
      });
  }

  /* ---------------- 注册 ---------------- */

  function autoLogin(username, password) {
    return Api.post('/api/login', { username: username, password: password }, { redirectOn401: false })
      .then(function (res) {
        if (res.ok && res.data) {
          redirectAfterLogin(res.data);
          return true;
        }
        return false;
      });
  }

  function handleRegisterSubmit(event) {
    event.preventDefault();

    var errorEl = byId('register-error');
    var submitBtn = byId('register-submit');
    clearError(errorEl);

    var usernameInput = byId('register-username');
    var passwordInput = byId('register-password');
    var displayNameInput = byId('register-display-name');
    var roleSelect = byId('register-role');

    var username = usernameInput ? usernameInput.value.trim() : '';
    var password = passwordInput ? passwordInput.value : '';
    var displayName = displayNameInput ? displayNameInput.value.trim() : '';
    var role = roleSelect ? roleSelect.value : '';

    var localFields = {};
    if (!username) {
      localFields.username = '请输入用户名';
    } else if (username.length < 3 || username.length > 32) {
      localFields.username = '用户名长度需为 3-32 位';
    }
    if (!password) {
      localFields.password = '请输入密码';
    } else if (password.length < 6) {
      localFields.password = '密码至少 6 位';
    }
    if (!displayName) {
      localFields.display_name = '请输入显示姓名';
    }
    if (!role) {
      localFields.role = '请选择角色';
    }
    if (Object.keys(localFields).length > 0) {
      showError(errorEl, {
        code: 'VALIDATION_ERROR',
        message: '请检查填写内容',
        fields: localFields
      });
      return;
    }

    setBusy(submitBtn, true, '注册中…');
    Api.post('/api/register', {
      username: username,
      password: password,
      role: role,
      display_name: displayName
    }, { redirectOn401: false })
      .then(function (res) {
        if (!res.ok) {
          setBusy(submitBtn, false);
          showError(errorEl, res.error);
          return;
        }
        var created = res.data || {};
        renderTopMessage('注册成功，正在为你登录…', 'success');
        return autoLogin(username, password).then(function (redirected) {
          setBusy(submitBtn, false);
          if (!redirected) {
            renderTopMessage('账号已创建，请使用新账号登录。', 'info');
            var loginUser = byId('login-username');
            var loginPass = byId('login-password');
            if (loginUser) loginUser.value = username;
            if (loginPass) {
              loginPass.value = '';
              loginPass.focus();
            }
          }
        });
      })
      .catch(function () {
        setBusy(submitBtn, false);
        showError(errorEl, { message: '网络异常，请稍后重试' });
      });
  }

  /* ---------------- 初始化 ---------------- */

  function init() {
    var loginForm = byId('login-form');
    if (loginForm) {
      loginForm.addEventListener('submit', handleLoginSubmit);
    }

    var registerForm = byId('register-form');
    if (registerForm) {
      registerForm.addEventListener('submit', handleRegisterSubmit);
    }

    // 已登录用户访问 /login 时提供快捷跳转提示
    Api.get('/api/me', { redirectOn401: false }).then(function (res) {
      if (res.ok && res.data && res.data.role) {
        renderTopMessage('你已登录为「' + (res.data.display_name || res.data.username) + '」，可继续切换账号或直接进入工作台。', 'info');
      }
    }).catch(function () {
      /* 静默忽略：登录页不因 /api/me 探测失败而阻塞 */
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window);
