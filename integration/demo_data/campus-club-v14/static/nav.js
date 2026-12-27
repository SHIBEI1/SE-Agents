/* static/nav.js — 导航渲染与退出登录
 *
 * 职责：
 *  - 调用 GET /api/me 识别当前会话角色
 *  - 按角色渲染 #app-nav 内可见入口（仅展示角色允许的链接）
 *  - 绑定 #nav-logout 退出登录（POST /api/logout）
 *  - 兼容各模板中不同 id 的导航链接元素，统一显隐控制
 *
 * 依赖：static/api.js（window.Api）
 */
(function (global) {
  'use strict';

  var ROLE_LABELS = {
    student: '学生',
    club_leader: '社团负责人',
    admin: '管理员'
  };

  // 链接元素 id -> 允许可见的角色集合（null 表示任何访客均可见）
  var LINK_ROLES = {
    'nav-login': null,
    'link-login': null,
    'nav-student-activities': ['student'],
    'link-activities': ['student'],
    'nav-leader-activities': ['club_leader'],
    'link-leader': ['club_leader'],
    'nav-admin-activities': ['admin'],
    'link-admin': ['admin'],
    'nav-logout': ['student', 'club_leader', 'admin', '__any_auth'],
    'link-logout': ['student', 'club_leader', 'admin', '__any_auth']
  };

  var HOME_LINK_IDS = ['nav-home'];

  var navConfig = {
    loaded: false,
    user: null,
    pending: null
  };

  function setHidden(id, hidden) {
    var el = document.getElementById(id);
    if (!el) return;
    if (hidden) {
      el.hidden = true;
      if (el.style) el.style.display = 'none';
    } else {
      el.hidden = false;
      if (el.style) el.style.display = '';
    }
  }

  function roleAllowed(role, allowed) {
    if (allowed === null) return true;
    if (allowed.indexOf('__any_auth') !== -1) {
      return role === 'student' || role === 'club_leader' || role === 'admin';
    }
    return role !== null && allowed.indexOf(role) !== -1;
  }

  function renderUserBadge(user) {
    var host = document.getElementById('nav-user');
    if (!host) return;
    while (host.firstChild) host.removeChild(host.firstChild);
    if (!user) {
      host.hidden = true;
      return;
    }
    host.hidden = false;
    var roleLabel = ROLE_LABELS[user.role] || user.role || '';
    var name = user.display_name || user.username || '';
    var text = name + '（' + roleLabel + '）';
    host.textContent = text;
    host.setAttribute('data-role', user.role || '');
  }

  function applyVisibility(user) {
    var role = user ? user.role : null;
    Object.keys(LINK_ROLES).forEach(function (id) {
      var el = document.getElementById(id);
      if (!el) return;
      var allowed = LINK_ROLES[id];
      var show = roleAllowed(role, allowed);
      // 未登录访客：登录入口可见，其余受保护入口隐藏
      if (role === null && allowed !== null) show = false;
      setHidden(id, !show);
    });
    HOME_LINK_IDS.forEach(function (id) {
      var el = document.getElementById(id);
      if (el) setHidden(id, false);
    });
  }

  function bindLogout() {
    var ids = ['nav-logout', 'link-logout'];
    ids.forEach(function (id) {
      var el = document.getElementById(id);
      if (!el) return;
      if (el.getAttribute('data-nav-bound') === '1') return;
      el.setAttribute('data-nav-bound', '1');
      el.addEventListener('click', function (ev) {
        ev.preventDefault();
        doLogout(el);
      });
    });
  }

  function doLogout(triggerEl) {
    if (!global.Api || typeof global.Api.post !== 'function') {
      global.location.href = '/login';
      return;
    }
    var prevText = triggerEl ? triggerEl.textContent : '';
    if (triggerEl) {
      triggerEl.setAttribute('aria-disabled', 'true');
      triggerEl.classList.add('is-loading');
    }
    global.Api.post('/api/logout', {}, { redirectOn401: false }).then(function (res) {
      if (triggerEl) {
        triggerEl.removeAttribute('aria-disabled');
        triggerEl.classList.remove('is-loading');
        if (!res.ok) triggerEl.textContent = prevText;
      }
      // 无论服务端是否报 401，均回到登录页
      global.location.href = '/login';
    }, function () {
      if (triggerEl) {
        triggerEl.removeAttribute('aria-disabled');
        triggerEl.classList.remove('is-loading');
        triggerEl.textContent = prevText;
      }
      global.location.href = '/login';
    });
  }

  function loadMe() {
    if (!global.Api || typeof global.Api.get !== 'function') {
      return Promise.resolve(null);
    }
    if (navConfig.pending) return navConfig.pending;
    navConfig.pending = global.Api.get('/api/me', { redirectOn401: false }).then(function (res) {
      navConfig.pending = null;
      if (res.ok && res.data) {
        navConfig.user = res.data;
        navConfig.loaded = true;
        return res.data;
      }
      navConfig.user = null;
      navConfig.loaded = true;
      return null;
    }, function () {
      navConfig.pending = null;
      navConfig.user = null;
      navConfig.loaded = true;
      return null;
    });
    return navConfig.pending;
  }

  function refresh() {
    bindLogout();
    return loadMe().then(function (user) {
      renderUserBadge(user);
      applyVisibility(user);
      return user;
    });
  }

  // DOM 就绪后自动初始化
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () { refresh(); });
    } else {
      refresh();
    }
  }

  global.Nav = {
    refresh: refresh,
    loadMe: loadMe,
    getUser: function () { return navConfig.user; },
    logout: doLogout,
    ROLE_LABELS: ROLE_LABELS
  };
})(window);
