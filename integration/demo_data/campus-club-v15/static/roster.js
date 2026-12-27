(function (global) {
  'use strict';

  var ROSTER_API_PREFIX = '/api/activities/';
  var ROSTER_API_SUFFIX = '/registrations';
  var SESSION_CHECK_URL = '/api/me';
  var LOGIN_REDIRECT = '/login';

  var state = {
    activityId: null,
    activity: null,
    items: [],
    keyword: '',
    loading: false,
    loaded: false,
    requestSeq: 0
  };

  var els = {};

  function $(id) {
    return document.getElementById(id);
  }

  function api() {
    return global.CampusApi || null;
  }

  function escapeText(value) {
    if (api() && typeof api().escapeHtml === 'function') {
      return api().escapeHtml(value);
    }
    if (value === null || value === undefined) { return ''; }
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function parseActivityId() {
    var m = /^\/leader\/activities\/(\d+)\/roster/.exec(global.location.pathname || '');
    if (!m) { return null; }
    var n = parseInt(m[1], 10);
    return isNaN(n) || n <= 0 ? null : n;
  }

  function formatDateTime(value) {
    if (!value) { return '—'; }
    var text = String(value).replace('T', ' ');
    return text.length > 16 ? text.slice(0, 16) : text;
  }

  function show(el, visible) {
    if (!el) { return; }
    if (visible) {
      el.hidden = false;
      el.classList.remove('hidden');
    } else {
      el.hidden = true;
      el.classList.add('hidden');
    }
  }

  function setLoading(isLoading) {
    state.loading = isLoading;
    show(els.loadingState, isLoading);
  }

  function clearErrorBox() {
    if (!els.errorState) { return; }
    show(els.errorState, false);
    if (els.errorMessage) { els.errorMessage.textContent = ''; }
    if (els.errorFields) {
      els.errorFields.innerHTML = '';
      els.errorFields.hidden = true;
    }
  }

  function renderErrorBox(err) {
    if (!els.errorState) { return; }
    var code = err && err.code ? String(err.code) : '';
    var message = err && err.message ? String(err.message) : '加载失败，请稍后重试';
    if (els.errorMessage) {
      els.errorMessage.textContent = code ? (message + '（' + code + '）') : message;
    }
    if (els.errorFields) {
      var fields = err && err.fields && typeof err.fields === 'object' ? err.fields : null;
      var html = '';
      if (fields) {
        var items = [];
        Object.keys(fields).forEach(function (key) {
          var value = fields[key];
          var label = (api() && typeof api().fieldLabel === 'function') ? api().fieldLabel(key) : key;
          if (Array.isArray(value)) {
            value.forEach(function (item) {
              items.push('<li>' + escapeText(label) + '：' + escapeText(item) + '</li>');
            });
          } else if (value !== null && value !== undefined && String(value) !== '') {
            items.push('<li>' + escapeText(label) + '：' + escapeText(value) + '</li>');
          }
        });
        if (items.length > 0) {
          html = items.join('');
        }
      }
      els.errorFields.innerHTML = html;
      els.errorFields.hidden = html === '';
    }
    show(els.errorState, true);
  }

  function notifyError(err) {
    var text = (api() && typeof api().describeError === 'function')
      ? api().describeError(err)
      : (err && err.message ? err.message : '请求失败');
    if (api() && typeof api().showToast === 'function') {
      api().showToast(text, 'error');
    }
  }

  function notifySuccess(message) {
    if (api() && typeof api().showToast === 'function') {
      api().showToast(message, 'success');
    }
  }

  function redirectToLogin() {
    global.location.href = LOGIN_REDIRECT;
  }

  function handleAuthFailure(err) {
    if (api() && typeof api().handleUnauthenticated === 'function' && api().handleUnauthenticated(err, LOGIN_REDIRECT)) {
      return true;
    }
    if (err && (err.status === 401 || err.code === '401 UNAUTHENTICATED')) {
      redirectToLogin();
      return true;
    }
    return false;
  }

  function normalizeText(value) {
    return value === null || value === undefined ? '' : String(value);
  }

  function matchesKeyword(item, keyword) {
    if (!keyword) { return true; }
    var needle = keyword.toLowerCase();
    var username = normalizeText(item && item.username).toLowerCase();
    var displayName = normalizeText(item && item.display_name).toLowerCase();
    return username.indexOf(needle) !== -1 || displayName.indexOf(needle) !== -1;
  }

  function filteredItems() {
    var keyword = (state.keyword || '').trim();
    if (!keyword) { return state.items.slice(); }
    return state.items.filter(function (item) {
      return matchesKeyword(item, keyword);
    });
  }

  function renderActivityHeader() {
    var activity = state.activity || {};
    var title = activity.title || '报名名单';
    if (els.activityTitle) {
      els.activityTitle.textContent = title;
    }
    if (els.printActivityTitle) {
      els.printActivityTitle.textContent = title;
    }
    if (els.activityMeta) {
      var total = state.items.length;
      els.activityMeta.textContent = '报名总数：' + total + ' 人';
    }
    if (global.document) {
      global.document.title = title + ' · 报名名单 · 社团活动管理平台';
    }
  }

  function renderRows(list) {
    if (!els.rosterTbody) { return; }
    if (!list.length) {
      els.rosterTbody.innerHTML = '';
      return;
    }
    var html = list.map(function (item) {
      var username = normalizeText(item && item.username) || '—';
      var displayName = normalizeText(item && item.display_name) || '—';
      var registeredAt = formatDateTime(item && item.registered_at);
      return '<tr>' +
        '<td class="mono">' + escapeText(username) + '</td>' +
        '<td>' + escapeText(displayName) + '</td>' +
        '<td class="num">' + escapeText(registeredAt) + '</td>' +
        '</tr>';
    }).join('');
    els.rosterTbody.innerHTML = html;
  }

  function renderEmptyState(list) {
    if (!els.emptyState) { return; }
    var keyword = (state.keyword || '').trim();
    var hasAny = state.items.length > 0;
    var empty = list.length === 0;
    show(els.emptyState, empty);
    if (!empty) { return; }
    if (els.emptyTitle) {
      els.emptyTitle.textContent = hasAny ? '没有匹配的报名记录' : '暂无报名记录';
    }
    if (els.emptyDesc) {
      if (hasAny && keyword) {
        els.emptyDesc.textContent = '当前筛选关键词“' + keyword + '”没有匹配记录，可清空筛选查看全部名单。';
      } else if (hasAny) {
        els.emptyDesc.textContent = '当前筛选条件没有匹配记录，可清空筛选查看全部名单。';
      } else {
        els.emptyDesc.textContent = '当前活动还没有学生报名。';
      }
    }
  }

  function renderSummary(list) {
    if (!els.resultSummary) { return; }
    var keyword = (state.keyword || '').trim();
    var text;
    if (keyword) {
      text = '筛选“' + keyword + '”：显示 ' + list.length + ' / ' + state.items.length + ' 条报名记录';
    } else {
      text = '共 ' + state.items.length + ' 条报名记录';
    }
    els.resultSummary.textContent = text;
    els.resultSummary.hidden = false;
  }

  function renderTable() {
    var list = filteredItems();
    renderActivityHeader();
    renderRows(list);
    renderEmptyState(list);
    renderSummary(list);
  }

  function buildRosterUrl(activityId, keyword) {
    var url = ROSTER_API_PREFIX + encodeURIComponent(String(activityId)) + ROSTER_API_SUFFIX;
    var q = (keyword || '').trim();
    if (q) {
      url += '?q=' + encodeURIComponent(q);
    }
    return url;
  }

  function loadRoster(options) {
    var opts = options || {};
    var activityId = state.activityId;
    if (!activityId) {
      renderErrorBox({ code: '400 BAD_REQUEST', message: '缺少活动标识，无法加载报名名单' });
      return;
    }
    var seq = ++state.requestSeq;
    var keyword = opts.keyword === undefined ? state.keyword : opts.keyword;
    if (opts.keyword !== undefined) {
      state.keyword = opts.keyword;
    }

    clearErrorBox();
    setLoading(true);

    var client = api();
    if (!client || typeof client.get !== 'function') {
      setLoading(false);
      renderErrorBox({ code: 'NETWORK_ERROR', message: '页面脚本加载异常，请刷新后重试' });
      return;
    }

    client.get(buildRosterUrl(activityId, keyword)).then(function (data) {
      if (seq !== state.requestSeq) { return; }
      setLoading(false);
      state.loaded = true;
      var activity = (data && data.activity) || { id: activityId, title: '' };
      var items = (data && Array.isArray(data.items)) ? data.items : [];
      state.activity = activity;
      state.items = items;
      renderTable();
      if (opts.notify) {
        notifySuccess(opts.notify);
      }
    }).catch(function (err) {
      if (seq !== state.requestSeq) { return; }
      setLoading(false);
      if (handleAuthFailure(err)) { return; }
      renderErrorBox(err);
      notifyError(err);
    });
  }

  function applyLocalFilter() {
    var input = els.filterInput;
    state.keyword = input ? String(input.value || '') : '';
    if (!state.loaded) { return; }
    renderTable();
  }

  function clearFilter() {
    if (els.filterInput) {
      els.filterInput.value = '';
    }
    state.keyword = '';
    if (state.loaded) {
      renderTable();
      notifySuccess('已清空筛选，显示全部名单');
    }
  }

  function bindEvents() {
    if (els.filterInput) {
      var composing = false;
      els.filterInput.addEventListener('compositionstart', function () {
        composing = true;
      });
      els.filterInput.addEventListener('compositionend', function () {
        composing = false;
        applyLocalFilter();
      });
      els.filterInput.addEventListener('input', function () {
        if (composing) { return; }
        applyLocalFilter();
      });
      els.filterInput.addEventListener('search', function () {
        applyLocalFilter();
      });
    }
    if (els.btnClearFilter) {
      els.btnClearFilter.addEventListener('click', function (event) {
        if (event && typeof event.preventDefault === 'function') { event.preventDefault(); }
        clearFilter();
      });
    }
  }

  function cacheElements() {
    els.activityTitle = $('activity-title');
    els.activityMeta = $('activity-meta');
    els.filterInput = $('filter-input');
    els.btnClearFilter = $('btn-clear-filter');
    els.loadingState = $('loading-state');
    els.errorState = $('error-state');
    els.errorMessage = $('error-message');
    els.errorFields = $('error-fields');
    els.rosterTable = $('roster-table');
    els.rosterTbody = $('roster-tbody');
    els.emptyState = $('empty-state');
    els.emptyTitle = $('empty-title');
    els.emptyDesc = $('empty-desc');
    els.resultSummary = $('result-summary');
    els.printArea = $('print-area');
    els.printActivityTitle = $('print-activity-title');
    els.printTime = $('print-time');
  }

  function exposeState() {
    global.CampusRoster = {
      getActivityId: function () { return state.activityId; },
      getKeyword: function () { return state.keyword; },
      getItems: function () { return state.items.slice(); },
      getVisibleItems: function () { return filteredItems(); },
      reload: function () { state.loaded = false; loadRoster(); }
    };
  }

  function init() {
    cacheElements();
    state.activityId = parseActivityId();
    exposeState();
    bindEvents();

    if (!state.activityId) {
      setLoading(false);
      renderErrorBox({ code: '400 BAD_REQUEST', message: '活动标识无效，无法加载报名名单' });
      return;
    }

    if (els.filterInput) {
      state.keyword = String(els.filterInput.value || '');
    }

    loadRoster();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window);