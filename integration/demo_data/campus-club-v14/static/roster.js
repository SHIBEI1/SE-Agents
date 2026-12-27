/* static/roster.js — 负责人报名名单页
 *
 * 职责：
 *  - 从 URL 解析活动 id（/leader/activities/{id}/roster）
 *  - 调用 GET /api/activities/{id}/registrations?q= 加载名单
 *  - 关键词筛选（输入防抖）、清空筛选恢复全部
 *  - 空态渲染（无报名 / 筛选无结果）
 *  - 浏览器打印特性检测，渲染打印时间并触发浏览器打印
 *  - 422/403/404/网络错误的统一提示（复用 window.Api）
 *
 * 依赖：/static/api.js（window.Api）、模板 templates/roster.html 的 DOM id。
 * 不引用任何第三方库。
 */
(function (global) {
  'use strict';

  var Api = global.Api;
  if (!Api) {
    return;
  }

  var DEBOUNCE_MS = 250;

  var state = {
    activityId: null,
    activityTitle: '',
    query: '',
    total: 0,
    items: [],
    loading: false,
    requestSeq: 0,
    debounceTimer: null,
    printing: false
  };

  function byId(id) {
    return document.getElementById(id);
  }

  /* ---------- URL 解析 ---------- */

  function parseActivityId() {
    var path = global.location.pathname || '';
    var m = path.match(/\/leader\/activities\/(\d+)\/roster\/?$/);
    if (!m) {
      m = path.match(/\/leader\/activities\/(\d+)/);
    }
    if (!m) {
      return null;
    }
    var id = parseInt(m[1], 10);
    return isNaN(id) ? null : id;
  }

  /* ---------- 时间格式化 ---------- */

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function formatPrintTime(date) {
    var d = date || new Date();
    return (
      d.getFullYear() +
      '-' +
      pad2(d.getMonth() + 1) +
      '-' +
      pad2(d.getDate()) +
      ' ' +
      pad2(d.getHours()) +
      ':' +
      pad2(d.getMinutes())
    );
  }

  function formatRegisteredAt(value) {
    if (!value) {
      return '—';
    }
    var text = String(value);
    // 后端为 ISO-8601 文本，如 2026-05-01T10:21:33
    return text.replace('T', ' ').slice(0, 19);
  }

  /* ---------- 提示区 ---------- */

  function clearRosterMessage() {
    var box = byId('roster-message');
    if (box) {
      Api.clearMessage(box);
      box.hidden = true;
      box.className = 'alert alert-danger';
    }
  }

  function showRosterError(error) {
    var box = byId('roster-message');
    if (!box) {
      return;
    }
    box.hidden = false;
    box.className = 'alert alert-danger';
    if (error && error.fields) {
      Api.renderError(box, error);
    } else {
      Api.renderMessage(box, Api.describeError(error), 'error');
      box.className = 'alert alert-danger';
    }
  }

  /* ---------- 渲染 ---------- */

  function setMeta(text) {
    var meta = byId('roster-meta');
    if (meta) {
      meta.textContent = text;
    }
  }

  function setTitle(title) {
    var titleEl = byId('roster-title');
    if (titleEl) {
      titleEl.textContent = title || '报名名单';
    }
    var printName = byId('print-activity-name');
    if (printName) {
      printName.textContent = title || '';
    }
    document.title = (title ? title + ' · ' : '') + '报名名单 · 校园社团活动管理平台';
  }

  function renderPrintTime() {
    var el = byId('print-time');
    if (el) {
      el.textContent = '打印时间：' + formatPrintTime(new Date());
    }
  }

  function renderLoading() {
    var tbody = byId('roster-list');
    var empty = byId('roster-empty');
    if (tbody) {
      Api.clearChildren(tbody);
      var tr = document.createElement('tr');
      var td = document.createElement('td');
      td.colSpan = 3;
      td.className = 'state-cell';
      td.textContent = '名单加载中…';
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    if (empty) {
      empty.hidden = true;
    }
  }

  function renderItems(items) {
    var tbody = byId('roster-list');
    var empty = byId('roster-empty');
    if (!tbody) {
      return;
    }
    Api.clearChildren(tbody);

    if (!items || items.length === 0) {
      if (empty) {
        empty.hidden = false;
        empty.textContent = state.query
          ? '没有匹配“' + state.query + '”的报名记录，试试清空筛选。'
          : '暂无报名记录。';
      }
      return;
    }

    if (empty) {
      empty.hidden = true;
    }

    items.forEach(function (item) {
      var tr = document.createElement('tr');

      var tdUser = document.createElement('td');
      tdUser.textContent = item.username || '—';
      tr.appendChild(tdUser);

      var tdName = document.createElement('td');
      tdName.textContent = item.display_name || '—';
      tr.appendChild(tdName);

      var tdTime = document.createElement('td');
      tdTime.className = 'num time-col';
      tdTime.textContent = formatRegisteredAt(item.registered_at);
      tr.appendChild(tdTime);

      tbody.appendChild(tr);
    });
  }

  function renderCount() {
    var total = state.total || 0;
    var suffix = state.query ? '（筛选关键词：' + state.query + '）' : '';
    setMeta('共 ' + total + ' 条报名记录' + suffix);
  }

  /* ---------- 数据加载 ---------- */

  function buildRosterUrl(activityId, query) {
    var base = '/api/activities/' + encodeURIComponent(String(activityId)) + '/registrations';
    if (query) {
      return base + '?q=' + encodeURIComponent(query);
    }
    return base;
  }

  function loadRoster() {
    if (state.activityId === null) {
      showRosterError({ message: '缺少活动标识，无法加载名单。' });
      setMeta('无法加载名单');
      return;
    }

    var seq = ++state.requestSeq;
    state.loading = true;
    var printBtn = byId('roster-print');
    if (printBtn) {
      printBtn.disabled = true;
    }

    clearRosterMessage();
    renderLoading();
    setMeta('名单加载中…');

    Api.get(buildRosterUrl(state.activityId, state.query), { redirectOn401: true }).then(function (res) {
      if (seq !== state.requestSeq) {
        return; // 丢弃过期响应
      }
      state.loading = false;
      if (printBtn) {
        printBtn.disabled = false;
      }

      if (!res.ok) {
        showRosterError(res.error);
        setMeta('名单加载失败');
        renderItems([]);
        var empty = byId('roster-empty');
        if (empty) {
          empty.hidden = false;
          empty.textContent = '名单加载失败，请根据上方提示重试。';
        }
        return;
      }

      var data = res.data || {};
      var activity = data.activity || {};
      state.activityTitle = activity.title || state.activityTitle || '';
      state.total = typeof data.total === 'number' ? data.total : (data.items ? data.items.length : 0);
      state.items = data.items || [];

      setTitle(state.activityTitle || '报名名单');
      renderItems(state.items);
      renderCount();
      renderPrintTime();
    });
  }

  /* ---------- 筛选 ---------- */

  function applyFilter(query) {
    var normalized = (query || '').trim();
    state.query = normalized;
    loadRoster();
  }

  function onFilterInput() {
    var input = byId('roster-filter');
    if (!input) {
      return;
    }
    var value = input.value || '';
    if (state.debounceTimer) {
      global.clearTimeout(state.debounceTimer);
    }
    state.debounceTimer = global.setTimeout(function () {
      state.debounceTimer = null;
      applyFilter(value);
    }, DEBOUNCE_MS);
  }

  function onClearClick() {
    var input = byId('roster-filter');
    if (input) {
      input.value = '';
    }
    if (state.debounceTimer) {
      global.clearTimeout(state.debounceTimer);
      state.debounceTimer = null;
    }
    applyFilter('');
    if (input && typeof input.focus === 'function') {
      input.focus();
    }
  }

  /* ---------- 打印 ---------- */

  function printSupported() {
    return typeof global.print === 'function';
  }

  function setupPrintButton() {
    var btn = byId('roster-print');
    if (!btn) {
      return;
    }
    if (!printSupported()) {
      btn.hidden = true;
      btn.disabled = true;
      return;
    }
    btn.hidden = false;
    btn.disabled = false;
    btn.addEventListener('click', function () {
      if (state.printing) {
        return;
      }
      state.printing = true;
      try {
        renderPrintTime();
      } catch (e) {
        // 忽略渲染失败，不影响打印
      }
      try {
        global.print();
      } finally {
        global.setTimeout(function () {
          state.printing = false;
        }, 400);
      }
    });
  }

  /* ---------- 事件绑定 ---------- */

  function bindEvents() {
    var input = byId('roster-filter');
    if (input) {
      input.addEventListener('input', onFilterInput);
      input.addEventListener('keydown', function (evt) {
        if (evt.key === 'Enter') {
          evt.preventDefault();
          if (state.debounceTimer) {
            global.clearTimeout(state.debounceTimer);
            state.debounceTimer = null;
          }
          applyFilter(input.value || '');
        }
      });
    }

    var clearBtn = byId('roster-clear');
    if (clearBtn) {
      clearBtn.addEventListener('click', onClearClick);
    }

    var form = byId('roster-filter-form');
    if (form) {
      form.addEventListener('submit', function (evt) {
        evt.preventDefault();
        if (input) {
          applyFilter(input.value || '');
        }
      });
    }

    setupPrintButton();

    global.addEventListener('beforeprint', function () {
      renderPrintTime();
    });

    global.addEventListener('afterprint', function () {
      state.printing = false;
    });
  }

  /* ---------- 初始化 ---------- */

  function init() {
    state.activityId = parseActivityId();
    setupPrintButton();
    bindEvents();
    renderPrintTime();

    var input = byId('roster-filter');
    if (input) {
      var initialQ = '';
      try {
        var params = new global.URLSearchParams(global.location.search || '');
        initialQ = params.get('q') || '';
      } catch (e) {
        initialQ = '';
      }
      if (initialQ) {
        input.value = initialQ;
      }
      state.query = initialQ.trim();
    }

    loadRoster();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window);
