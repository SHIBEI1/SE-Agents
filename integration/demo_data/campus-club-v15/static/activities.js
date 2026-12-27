/* static/activities.js — 学生活动列表渲染与报名提交
   依赖：static/api.js（window.CampusApi）、templates/activities.html 中的 DOM 结构。
   接口：GET /api/activities/published、GET /api/me/registrations、POST /api/activities/{id}/registrations */
(function (global) {
  'use strict';

  var Api = global.CampusApi;

  var listEl, emptyEl, loadingEl, filterInput, refreshBtn, toastEl;
  var state = {
    activities: [],
    registeredIds: {},
    currentUser: null,
    keyword: '',
    loading: false
  };

  function $(id) { return document.getElementById(id); }

  function formatTime(value) {
    if (!value) { return ''; }
    var text = String(value).replace('T', ' ');
    return text.length >= 16 ? text.slice(0, 16) : text;
  }

  function showLoading(flag) {
    if (!loadingEl) { return; }
    loadingEl.hidden = !flag;
  }

  function showEmpty(flag, titleText, descText) {
    if (!emptyEl) { return; }
    emptyEl.hidden = !flag;
    if (flag) {
      var h = emptyEl.querySelector('h2');
      var p = emptyEl.querySelector('p');
      if (h && titleText) { h.textContent = titleText; }
      if (p && descText) { p.textContent = descText; }
    }
  }

  function toast(message, kind) {
    if (Api && typeof Api.showToast === 'function') {
      Api.showToast(message, kind);
      return;
    }
    if (toastEl) {
      toastEl.textContent = message || '';
      toastEl.hidden = !message;
    }
  }

  function isRegistered(activityId) {
    return !!state.registeredIds[String(activityId)];
  }

  function matchesKeyword(activity) {
    var kw = state.keyword.trim().toLowerCase();
    if (!kw) { return true; }
    var haystack = [activity.title, activity.location, activity.description]
      .map(function (v) { return String(v || '').toLowerCase(); })
      .join(' ');
    return haystack.indexOf(kw) !== -1;
  }

  function createCard(activity) {
    var esc = Api.escapeHtml;
    var card = document.createElement('article');
    card.className = 'card activity-card';
    card.setAttribute('data-activity-id', String(activity.id));

    var registered = isRegistered(activity.id);
    var canRegister = state.currentUser && state.currentUser.role === 'student';

    var html = '';
    html += '<header class="card-head">';
    html += '<h2 class="card-title">' + esc(activity.title) + '</h2>';
    html += '<span class="badge ' + (registered ? 'badge-success' : 'badge-neutral') + '">';
    html += registered ? '已报名' : '可报名';
    html += '</span>';
    html += '</header>';
    html += '<dl class="card-meta">';
    html += '<div><dt>活动时间</dt><dd class="mono tabular">' + esc(formatTime(activity.starts_at)) + '</dd></div>';
    html += '<div><dt>活动地点</dt><dd>' + esc(activity.location) + '</dd></div>';
    html += '</dl>';
    html += '<p class="card-desc">' + esc(activity.description) + '</p>';
    html += '<footer class="card-actions">';

    if (!state.currentUser) {
      html += '<a class="btn btn-primary" href="/login">登录后报名</a>';
    } else if (!canRegister) {
      html += '<span class="hint">仅学生账号可报名活动</span>';
    } else if (registered) {
      html += '<button type="button" class="btn btn-secondary" disabled>已报名</button>';
    } else {
      html += '<button type="button" class="btn btn-primary" data-action="register" data-activity-id="' + esc(activity.id) + '">报名参加</button>';
    }
    html += '</footer>';
    card.innerHTML = html;
    return card;
  }

  function render() {
    if (!listEl) { return; }
    listEl.innerHTML = '';

    var visible = state.activities.filter(matchesKeyword);

    if (state.activities.length === 0) {
      showEmpty(true, '暂无可报名活动', '当前没有已发布的活动，请稍后再来查看。');
      return;
    }
    if (visible.length === 0) {
      showEmpty(true, '没有匹配的活动', '请调整关键词后重试，或清空筛选以查看全部活动。');
      return;
    }
    showEmpty(false);

    visible.forEach(function (activity) {
      listEl.appendChild(createCard(activity));
    });
  }

  function handleUnauthorized(err) {
    if (Api.handleUnauthenticated && Api.handleUnauthenticated(err, '/login')) {
      return true;
    }
    return false;
  }

  function loadRegistered() {
    if (!state.currentUser || state.currentUser.role !== 'student') {
      state.registeredIds = {};
      return Promise.resolve();
    }
    return Api.get('/api/me/registrations').then(function (data) {
      var ids = {};
      var items = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : []);
      items.forEach(function (item) {
        if (item && item.activity_id !== undefined && item.activity_id !== null) {
          ids[String(item.activity_id)] = true;
        } else if (item && item.id !== undefined && item.id !== null) {
          ids[String(item.id)] = true;
        }
      });
      state.registeredIds = ids;
    }).catch(function (err) {
      if (handleUnauthorized(err)) { return; }
      // 列表已可展示，报名状态加载失败仅提示
      toast(Api.describeError(err), 'warning');
    });
  }

  function loadPublished() {
    return Api.get('/api/activities/published').then(function (data) {
      var items = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : []);
      state.activities = items;
    });
  }

  function refresh() {
    if (state.loading) { return; }
    state.loading = true;
    showLoading(true);
    if (refreshBtn) { refreshBtn.disabled = true; }

    Api.get('/api/me').then(function (user) {
      state.currentUser = user;
    }).catch(function (err) {
      state.currentUser = null;
      if (err && err.status === 401) { return; }
      throw err;
    }).then(function () {
      return loadRegistered();
    }).then(function () {
      return loadPublished();
    }).then(function () {
      render();
    }).catch(function (err) {
      if (handleUnauthorized(err)) { return; }
      state.activities = [];
      if (listEl) { listEl.innerHTML = ''; }
      showEmpty(true, '活动列表加载失败', Api.describeError(err));
    }).then(function () {
      state.loading = false;
      showLoading(false);
      if (refreshBtn) { refreshBtn.disabled = false; }
    });
  }

  function submitRegistration(activityId, button) {
    if (!button) { return; }
    button.disabled = true;
    var originalText = button.textContent;
    button.textContent = '提交中…';

    Api.post('/api/activities/' + encodeURIComponent(activityId) + '/registrations', null).then(function () {
      state.registeredIds[String(activityId)] = true;
      toast('报名成功', 'success');
      render();
    }).catch(function (err) {
      if (handleUnauthorized(err)) { return; }
      if (err && err.status === 409) {
        state.registeredIds[String(activityId)] = true;
        toast('你已报名该活动，无需重复提交', 'warning');
        render();
        return;
      }
      toast(Api.describeError(err), 'error');
      button.disabled = false;
      button.textContent = originalText;
    });
  }

  function bindEvents() {
    if (listEl) {
      listEl.addEventListener('click', function (event) {
        var target = event.target;
        if (!target || !target.getAttribute) { return; }
        var action = target.getAttribute('data-action');
        if (action !== 'register') { return; }
        var id = target.getAttribute('data-activity-id');
        if (!id) { return; }
        event.preventDefault();
        submitRegistration(id, target);
      });
    }

    if (filterInput) {
      filterInput.addEventListener('input', function () {
        state.keyword = filterInput.value || '';
        render();
      });
    }

    if (refreshBtn) {
      refreshBtn.addEventListener('click', function () {
        refresh();
      });
    }
  }

  function init() {
    listEl = $('activity-list');
    emptyEl = $('empty-state');
    loadingEl = $('loading-state');
    filterInput = $('filter-input');
    refreshBtn = $('btn-refresh');
    toastEl = $('toast');

    if (!listEl || !Api) { return; }
    bindEvents();
    refresh();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window);
