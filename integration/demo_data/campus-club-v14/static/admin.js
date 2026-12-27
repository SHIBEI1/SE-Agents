/* static/admin.js — 管理员只读页面逻辑
 *
 * 职责：
 *  - /admin/activities 汇总列表：GET /api/admin/activities 渲染只读表格
 *  - /admin/activities/{id} 详情：GET /api/admin/activities/{id} 渲染活动信息与报名学生摘要
 *  - 只读视图：不提供创建、编辑、发布、报名或删除操作按钮
 *
 * 依赖：static/api.js 暴露的全局 window.Api
 */
(function (global) {
  'use strict';

  var Api = global.Api;
  if (!Api) return;

  var STATUS_LABELS = {
    draft: '未发布',
    published: '已发布'
  };

  function statusLabel(status) {
    return STATUS_LABELS[status] || status || '—';
  }

  function formatTime(value) {
    if (!value) return '—';
    return String(value).replace('T', ' ').slice(0, 16);
  }

  function clearNode(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function makeCell(text, className) {
    var td = document.createElement('td');
    if (className) td.className = className;
    td.textContent = text === null || text === undefined || text === '' ? '—' : String(text);
    return td;
  }

  function showMessage(text, kind) {
    var el = document.getElementById('admin-message');
    if (!el) return;
    clearNode(el);
    if (!text) {
      el.hidden = true;
      el.className = 'message';
      return;
    }
    el.hidden = false;
    el.className = 'message message-' + (kind || 'info');
    el.textContent = text;
  }

  function renderPlaceholderRow(tbody, colspan, text) {
    clearNode(tbody);
    var tr = document.createElement('tr');
    var td = document.createElement('td');
    td.colSpan = colspan;
    td.className = 'table-placeholder';
    td.textContent = text;
    tr.appendChild(td);
    tbody.appendChild(tr);
  }

  /* ----------------------------------------------------------------
   * 汇总列表页
   * ---------------------------------------------------------------- */
  function renderSummaryList(activities) {
    var tbody = document.getElementById('admin-summary-list');
    var empty = document.getElementById('admin-empty');
    if (!tbody) return;

    if (!activities || activities.length === 0) {
      renderPlaceholderRow(tbody, 6, '暂无活动数据');
      if (empty) empty.hidden = false;
      return;
    }
    if (empty) empty.hidden = true;

    clearNode(tbody);
    activities.forEach(function (item) {
      var tr = document.createElement('tr');
      tr.setAttribute('data-id', String(item.id));

      tr.appendChild(makeCell(item.title));
      tr.appendChild(makeCell(item.owner_username));

      var statusTd = document.createElement('td');
      var badge = document.createElement('span');
      badge.className = 'badge ' + (item.status === 'published' ? 'badge-published' : 'badge-draft');
      badge.textContent = statusLabel(item.status);
      statusTd.appendChild(badge);
      tr.appendChild(statusTd);

      tr.appendChild(makeCell(formatTime(item.starts_at), 'time-cell'));
      tr.appendChild(makeCell(String(item.registration_count === undefined ? 0 : item.registration_count), 'num'));

      var detailTd = document.createElement('td');
      var link = document.createElement('a');
      link.href = '/admin/activities/' + encodeURIComponent(String(item.id));
      link.className = 'btn btn-secondary btn-sm';
      link.textContent = '查看详情';
      detailTd.appendChild(link);
      tr.appendChild(detailTd);

      tbody.appendChild(tr);
    });
  }

  function loadSummaryList() {
    var tbody = document.getElementById('admin-summary-list');
    if (!tbody) return;

    renderPlaceholderRow(tbody, 6, '加载中…');
    showMessage('', 'info');

    Api.get('/api/admin/activities').then(function (res) {
      if (!res.ok) {
        renderPlaceholderRow(tbody, 6, '加载失败');
        showMessage(Api.describeError(res.error), 'error');
        return;
      }
      renderSummaryList(res.data || []);
    });
  }

  /* ----------------------------------------------------------------
   * 详情页
   * ---------------------------------------------------------------- */
  function detailItem(label, value, className) {
    var wrap = document.createElement('div');
    wrap.className = 'detail-item';
    var dt = document.createElement('span');
    dt.className = 'detail-label';
    dt.textContent = label;
    var dd = document.createElement('span');
    dd.className = 'detail-value' + (className ? (' ' + className) : '');
    dd.textContent = value === null || value === undefined || value === '' ? '—' : String(value);
    wrap.appendChild(dt);
    wrap.appendChild(dd);
    return wrap;
  }

  function renderDetail(payload) {
    var container = document.getElementById('admin-detail');
    if (!container) return;
    clearNode(container);

    var activity = payload && payload.activity ? payload.activity : {};
    var count = payload && payload.registration_count !== undefined ? payload.registration_count : 0;

    container.appendChild(detailItem('活动名称', activity.title));
    container.appendChild(detailItem('负责人账号', activity.owner_username));
    container.appendChild(detailItem('状态', statusLabel(activity.status)));
    container.appendChild(detailItem('开始时间', formatTime(activity.starts_at), 'time-cell'));
    container.appendChild(detailItem('活动地点', activity.location));
    container.appendChild(detailItem('活动说明', activity.description));
    container.appendChild(detailItem('报名人数', String(count), 'num'));
  }

  function renderRegistrations(payload) {
    var totalEl = document.getElementById('admin-registration-total');
    var wrap = document.getElementById('admin-registrations');
    if (!wrap) return;

    var items = payload && Array.isArray(payload.registrations) ? payload.registrations : [];
    if (totalEl) {
      totalEl.textContent = '共 ' + items.length + ' 条报名记录';
    }

    clearNode(wrap);

    if (items.length === 0) {
      var empty = document.createElement('p');
      empty.className = 'empty-state';
      empty.textContent = '该活动暂无报名记录。';
      wrap.appendChild(empty);
      return;
    }

    var table = document.createElement('table');
    table.className = 'data-table';

    var thead = document.createElement('thead');
    var headRow = document.createElement('tr');
    ['学生账号', '姓名', '报名时间'].forEach(function (text, index) {
      var th = document.createElement('th');
      th.scope = 'col';
      if (index === 2) th.className = 'time-cell';
      th.textContent = text;
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    var tbody = document.createElement('tbody');
    items.forEach(function (item) {
      var tr = document.createElement('tr');
      tr.appendChild(makeCell(item.username));
      tr.appendChild(makeCell(item.display_name));
      tr.appendChild(makeCell(formatTime(item.registered_at), 'time-cell'));
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
  }

  function loadDetail(activityId) {
    var container = document.getElementById('admin-detail');
    var regWrap = document.getElementById('admin-registrations');
    if (container) {
      clearNode(container);
      var loading = document.createElement('p');
      loading.className = 'empty';
      loading.textContent = '加载中…';
      container.appendChild(loading);
    }
    if (regWrap) {
      clearNode(regWrap);
      var loadingReg = document.createElement('p');
      loadingReg.className = 'empty';
      loadingReg.textContent = '加载中…';
      regWrap.appendChild(loadingReg);
    }
    showMessage('', 'info');

    Api.get('/api/admin/activities/' + encodeURIComponent(activityId)).then(function (res) {
      if (!res.ok) {
        if (container) {
          clearNode(container);
          var errP = document.createElement('p');
          errP.className = 'empty';
          errP.textContent = '无法加载活动详情';
          container.appendChild(errP);
        }
        if (regWrap) {
          clearNode(regWrap);
          var errReg = document.createElement('p');
          errReg.className = 'empty';
          errReg.textContent = '无法加载报名名单';
          regWrap.appendChild(errReg);
        }
        var totalEl = document.getElementById('admin-registration-total');
        if (totalEl) totalEl.textContent = '';
        showMessage(Api.describeError(res.error), 'error');
        return;
      }
      renderDetail(res.data || {});
      renderRegistrations(res.data || {});
    });
  }

  /* ----------------------------------------------------------------
   * 入口分发
   * ---------------------------------------------------------------- */
  function extractDetailId() {
    var match = /^\/admin\/activities\/(\d+)\/?$/.exec(global.location.pathname || '');
    return match ? match[1] : null;
  }

  function init() {
    if (document.getElementById('admin-summary-list')) {
      loadSummaryList();
      return;
    }
    var detailId = extractDetailId();
    if (detailId && document.getElementById('admin-detail')) {
      loadDetail(detailId);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window);
