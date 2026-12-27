/* static/admin_activities.js — 管理员只读汇总列表与详情渲染、刷新一致性
   仅使用浏览器原生能力与 /static/api.js 暴露的 window.CampusApi。
   页面路由：/admin/activities（列表）、/admin/activities/{id}（详情）。 */
(function (global) {
  'use strict';

  var Api = global.CampusApi;

  var STATUS_LABELS = { draft: '草稿', published: '已发布' };

  function byId(id) {
    return document.getElementById(id);
  }

  function escapeHtml(value) {
    if (Api && typeof Api.escapeHtml === 'function') {
      return Api.escapeHtml(value);
    }
    if (value === null || value === undefined) { return ''; }
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function show(el, visible) {
    if (!el) { return; }
    el.hidden = !visible;
    if (visible) { el.classList.remove('hidden'); } else { el.classList.add('hidden'); }
  }

  function setText(el, text) {
    if (el) { el.textContent = text === null || text === undefined ? '' : String(text); }
  }

  function formatDateTime(value) {
    if (!value) { return '—'; }
    var text = String(value);
    return text.replace('T', ' ').slice(0, 16);
  }

  function statusLabel(status) {
    return STATUS_LABELS[status] || (status || '未知');
  }

  function statusClass(status) {
    return status === 'published' ? 'status-published' : 'status-draft';
  }

  /* ---------- 错误与加载态 ---------- */

  function clearError() {
    var box = byId('error-state');
    var title = byId('error-title');
    var message = byId('error-message');
    var fields = byId('error-fields');
    if (title) { setText(title, '加载失败'); }
    if (message) { setText(message, ''); }
    if (fields) {
      fields.innerHTML = '';
      fields.hidden = true;
    }
    show(box, false);
  }

  function renderError(err) {
    var box = byId('error-state');
    var title = byId('error-title');
    var message = byId('error-message');
    var fields = byId('error-fields');

    var code = (err && err.code) ? String(err.code) : '';
    var msg = (err && err.message) ? String(err.message) : '请求失败，请稍后重试';
    if (Api && typeof Api.describeError === 'function') {
      var described = Api.describeError(err);
      if (described) { msg = described; }
    }

    if (code === '401 UNAUTHENTICATED' || (err && err.status === 401)) {
      setText(title, '需要登录');
      if (code) {
        setText(message, '[' + code + '] ' + msg + '（即将跳转到管理员登录页）');
      } else {
        setText(message, msg + '（即将跳转到管理员登录页）');
      }
    } else if (code === '403 FORBIDDEN' || (err && err.status === 403)) {
      setText(title, '无权访问');
      if (code) { setText(message, '[' + code + '] ' + msg); } else { setText(message, msg); }
    } else {
      setText(title, '加载失败');
      if (code) { setText(message, '[' + code + '] ' + msg); } else { setText(message, msg); }
    }

    if (fields) {
      var items = [];
      if (err && err.fields && typeof err.fields === 'object') {
        Object.keys(err.fields).forEach(function (key) {
          var value = err.fields[key];
          var label = (Api && typeof Api.fieldLabel === 'function') ? Api.fieldLabel(key) : key;
          if (Array.isArray(value)) {
            value.forEach(function (item) {
              items.push('<li><span class="field-name">' + escapeHtml(label) + '</span>' + escapeHtml(String(item)) + '</li>');
            });
          } else if (value !== null && value !== undefined && String(value) !== '') {
            items.push('<li><span class="field-name">' + escapeHtml(label) + '</span>' + escapeHtml(String(value)) + '</li>');
          }
        });
      }
      if (items.length > 0) {
        fields.innerHTML = items.join('');
        fields.hidden = false;
      } else {
        fields.innerHTML = '';
        fields.hidden = true;
      }
    }
    show(box, true);
  }

  function setLoading(visible) {
    show(byId('loading-state'), visible);
  }

  function toast(message, kind) {
    if (Api && typeof Api.showToast === 'function') {
      Api.showToast(message, kind);
      return;
    }
    var el = byId('toast');
    if (!el) { return; }
    el.textContent = String(message || '');
    el.className = 'toast show' + (kind === 'error' ? ' toast-error' : kind === 'success' ? ' toast-success' : '');
    el.hidden = false;
    global.setTimeout(function () {
      el.className = 'toast';
      el.hidden = true;
    }, 3200);
  }

  function handleAuthFailure(err) {
    if (!err) { return false; }
    if (err.status === 401 || err.code === '401 UNAUTHENTICATED') {
      redirectToAdminLogin();
      return true;
    }
    return false;
  }

  function redirectToAdminLogin() {
    global.setTimeout(function () {
      global.location.href = '/admin/login';
    }, 600);
  }

  /* ---------- 汇总列表页 ---------- */

  var listTableShown = false;

  function renderSummaryRows(items) {
    var tbody = byId('summary-tbody');
    if (!tbody) { return; }
    var html = items.map(function (item) {
      var id = item && item.id !== undefined && item.id !== null ? String(item.id) : '';
      var title = escapeHtml(item && item.title ? item.title : '（无标题）');
      var owner = escapeHtml(item && item.owner_username ? item.owner_username : '—');
      var status = (item && item.status) ? String(item.status) : 'draft';
      var count = (item && item.registration_count !== undefined && item.registration_count !== null)
        ? item.registration_count : 0;
      var startsAt = escapeHtml(formatDateTime(item && item.starts_at));

      var detailHref = id ? ('/admin/activities/' + encodeURIComponent(id)) : '#';
      var detailLink = id
        ? '<a class="detail-link" data-action="detail" href="' + detailHref + '">查看详情</a>'
        : '<span class="mono">—</span>';

      return ''
        + '<tr data-activity-id="' + escapeHtml(id) + '">'
        + '  <td class="mono">' + escapeHtml(id) + '</td>'
        + '  <td>' + title + '</td>'
        + '  <td>' + owner + '</td>'
        + '  <td><span class="status-pill ' + statusClass(status) + '">' + escapeHtml(statusLabel(status)) + '</span></td>'
        + '  <td class="time-cell">' + startsAt + '</td>'
        + '  <td class="num">' + escapeHtml(String(count)) + '</td>'
        + '  <td>' + detailLink + '</td>'
        + '</tr>';
    }).join('');
    tbody.innerHTML = html;
  }

  function loadSummary() {
    var btn = byId('btn-refresh');
    if (btn) { btn.disabled = true; }
    clearError();
    setLoading(true);
    show(byId('empty-state'), false);
    show(byId('summary-table-wrap'), false);
    listTableShown = false;

    Api.get('/api/admin/activities')
      .then(function (data) {
        var items = Array.isArray(data) ? data : [];
        setLoading(false);
        if (items.length === 0) {
          show(byId('empty-state'), true);
          show(byId('summary-table-wrap'), false);
          toast('当前没有活动记录', 'warning');
          return;
        }
        renderSummaryRows(items);
        show(byId('empty-state'), false);
        show(byId('summary-table-wrap'), true);
        listTableShown = true;
        toast('已刷新，共 ' + items.length + ' 个活动', 'success');
      })
      .catch(function (err) {
        setLoading(false);
        show(byId('summary-table-wrap'), false);
        show(byId('empty-state'), false);
        renderError(err);
        if (handleAuthFailure(err)) {
          toast('登录已过期，正在跳转到管理员登录页', 'warning');
        } else {
          toast('加载活动汇总失败', 'error');
        }
      })
      .then(function () {
        if (btn) { btn.disabled = false; }
      });
  }

  function initListPage() {
    var btn = byId('btn-refresh');
    if (btn) {
      btn.addEventListener('click', function () {
        loadSummary();
      });
    }
    fixLogoutLink();
    loadSummary();
  }

  /* 顶部“切换账号”链接：显式退出当前会话再进入登录页，保证会话清理。 */
  function fixLogoutLink() {
    var link = byId('logout-link');
    if (!link) { return; }
    link.addEventListener('click', function (event) {
      event.preventDefault();
      Api.post('/api/logout', null)
        .catch(function () { return null; })
        .then(function () {
          global.location.href = '/admin/login';
        });
    });
  }

  /* ---------- 详情页 ---------- */

  function setField(el, text) {
    if (!el) { return; }
    if (text === null || text === undefined || text === '') {
      el.textContent = '—';
    } else {
      el.textContent = String(text);
    }
  }

  function extractActivityIdFromPath() {
    var path = global.location.pathname || '';
    var match = /\/admin\/activities\/(\d+)\/?$/.exec(path);
    return match ? match[1] : null;
  }

  function renderDetail(data) {
    var activity = (data && data.activity) ? data.activity : (data || {});
    var count = 0;
    if (data && data.registration_count !== undefined && data.registration_count !== null) {
      count = data.registration_count;
    } else if (activity && activity.registration_count !== undefined && activity.registration_count !== null) {
      count = activity.registration_count;
    }

    setField(byId('activity-title'), activity.title || '—');
    setField(byId('activity-title-value'), activity.title || '—');
    setField(byId('activity-owner'), activity.owner_username || '—');
    setField(byId('activity-starts-at'), formatDateTime(activity.starts_at));
    setField(byId('activity-location'), activity.location || '—');
    setField(byId('activity-description'), activity.description || '—');
    setField(byId('activity-created-at'), formatDateTime(activity.created_at));
    setField(byId('activity-published-at'), formatDateTime(activity.published_at));
    setField(byId('registration-count'), String(count));

    var badge = byId('activity-status-badge');
    if (badge) {
      var status = (activity.status) ? String(activity.status) : 'draft';
      badge.textContent = statusLabel(status);
      badge.className = 'status-pill ' + statusClass(status);
    }

    var students = [];
    if (data && Array.isArray(data.students)) {
      students = data.students;
    } else if (data && Array.isArray(data.items)) {
      students = data.items;
    } else if (data && Array.isArray(data.registrations)) {
      students = data.registrations;
    }

    var tbody = byId('student-tbody');
    var wrap = byId('student-list-wrap');
    var empty = byId('student-empty-state');

    if (tbody) {
      tbody.innerHTML = students.map(function (student) {
        var username = escapeHtml(student && student.username ? student.username : '—');
        var displayName = escapeHtml(student && student.display_name ? student.display_name : '—');
        var registeredAt = escapeHtml(formatDateTime(student && student.registered_at));
        var sid = (student && student.student_id !== undefined && student.student_id !== null)
          ? escapeHtml(String(student.student_id)) : '—';
        return ''
          + '<tr>'
          + '  <td class="mono">' + sid + '</td>'
          + '  <td>' + username + '</td>'
          + '  <td>' + displayName + '</td>'
          + '  <td class="time-cell">' + registeredAt + '</td>'
          + '</tr>';
      }).join('');
    }

    if (students.length === 0) {
      show(wrap, false);
      show(empty, true);
    } else {
      show(wrap, true);
      show(empty, false);
    }
    show(byId('detail-card'), true);
    show(byId('registration-card'), true);
  }

  function loadDetail(activityId) {
    clearError();
    setLoading(true);
    show(byId('detail-card'), false);
    show(byId('registration-card'), false);
    show(byId('student-empty-state'), false);
    show(byId('student-list-wrap'), false);

    if (!activityId) {
      setLoading(false);
      renderError({ code: '400 BAD_REQUEST', message: '缺少活动标识，无法查看详情' });
      return;
    }

    Api.get('/api/admin/activities/' + encodeURIComponent(activityId))
      .then(function (data) {
        setLoading(false);
        renderDetail(data || {});
      })
      .catch(function (err) {
        setLoading(false);
        show(byId('detail-card'), false);
        show(byId('registration-card'), false);
        if (err && (err.status === 404 || err.code === '404 NOT_FOUND')) {
          setText(byId('error-title'), '活动不存在');
          setText(byId('error-message'), '未找到该活动记录，可能已被删除或标识有误。');
          var fields = byId('error-fields');
          if (fields) { fields.innerHTML = ''; fields.hidden = true; }
          show(byId('error-state'), true);
        } else if (!handleAuthFailure(err)) {
          renderError(err);
        }
        if (!handleAuthFailure(err) && !(err && (err.status === 404 || err.code === '404 NOT_FOUND'))) {
          toast('加载活动详情失败', 'error');
        }
      });
  }

  function initDetailPage() {
    var activityId = extractActivityIdFromPath();
    fixLogoutLink();

    var back = byId('back-link');
    if (back && back.tagName === 'A') {
      back.addEventListener('click', function (event) {
        event.preventDefault();
        global.location.href = '/admin/activities';
      });
    }

    var refresh = byId('btn-refresh');
    if (refresh) {
      refresh.addEventListener('click', function () {
        loadDetail(activityId);
      });
    }

    loadDetail(activityId);
  }

  /* ---------- 入口 ---------- */

  function boot() {
    if (!Api) {
      return;
    }
    var hasList = !!byId('summary-table') || !!byId('summary-tbody');
    var hasDetail = !!byId('detail-card') || !!byId('activity-title-value');

    if (hasList) {
      initListPage();
    } else if (hasDetail) {
      initDetailPage();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  global.CampusAdminActivities = {
    loadSummary: loadSummary,
    loadDetail: loadDetail,
    formatDateTime: formatDateTime,
    statusLabel: statusLabel
  };
})(window);
