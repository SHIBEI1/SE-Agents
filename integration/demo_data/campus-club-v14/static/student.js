/* static/student.js — 学生活动列表与报名
 *
 * 依赖：global.Api（static/api.js）、templates/activities.html 中的 DOM：
 *   #activity-list、#student-message、#my-registrations
 *
 * 行为：
 *  - GET /api/activities/published 渲染已发布活动
 *  - POST /api/activities/{id}/registrations 报名，已报名按钮禁用
 *  - GET /api/me/registrations 渲染我的报名，用于标记已报名状态
 *  - 错误统一通过 Api.renderError 渲染，422 字段明细不被吞掉
 *  - 未登录：Api 默认 401 跳转 /login；本页在渲染前先探测 /api/me
 */
(function (global) {
  'use strict';

  var Api = global.Api;
  if (!Api) return;

  var dom = {};
  var state = {
    me: null,
    activities: [],
    myRegistrations: [],
    registeredIds: {},
    busy: false
  };

  function $(id) {
    return document.getElementById(id);
  }

  function collect() {
    dom.message = $('student-message');
    dom.list = $('activity-list');
    dom.mine = $('my-registrations');
  }

  function formatTime(value) {
    if (!value) return '—';
    return String(value).replace('T', ' ');
  }

  /* ---------- 提示区 ---------- */

  function showLoading(text) {
    if (!dom.message) return;
    Api.renderMessage(dom.message, text || '正在加载…', 'info');
  }

  function showSuccess(text) {
    if (!dom.message) return;
    Api.renderMessage(dom.message, text, 'success');
  }

  function showError(err) {
    if (!dom.message) return;
    Api.renderError(dom.message, err);
  }

  /* ---------- 列表渲染 ---------- */

  function makeBadge(text, kind) {
    var span = document.createElement('span');
    span.className = 'badge badge-' + (kind || 'neutral');
    span.textContent = text;
    return span;
  }

  function renderActivities() {
    if (!dom.list) return;
    Api.clearChildren(dom.list);

    if (!state.activities.length) {
      var empty = document.createElement('div');
      empty.className = 'empty-state';
      var title = document.createElement('p');
      title.className = 'empty-title';
      title.textContent = '暂无已发布活动';
      var hint = document.createElement('p');
      hint.className = 'hint';
      hint.textContent = '社团负责人发布活动后，这里会出现可报名的活动。';
      empty.appendChild(title);
      empty.appendChild(hint);
      dom.list.appendChild(empty);
      return;
    }

    state.activities.forEach(function (act) {
      var card = document.createElement('article');
      card.className = 'card activity-card';
      card.setAttribute('data-id', String(act.id));

      var head = document.createElement('div');
      head.className = 'card-head';

      var h3 = document.createElement('h3');
      h3.className = 'card-title';
      h3.textContent = act.title || '（未命名活动）';
      head.appendChild(h3);

      var registered = !!state.registeredIds[act.id];
      head.appendChild(registered ? makeBadge('已报名', 'success') : makeBadge('可报名', 'accent'));
      card.appendChild(head);

      var meta = document.createElement('dl');
      meta.className = 'meta-list';
      appendMeta(meta, '时间', formatTime(act.starts_at));
      appendMeta(meta, '地点', act.location || '—');
      card.appendChild(meta);

      var desc = document.createElement('p');
      desc.className = 'card-desc';
      desc.textContent = act.description || '（暂无说明）';
      card.appendChild(desc);

      var actions = document.createElement('div');
      actions.className = 'card-actions';

      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = registered ? 'btn btn-secondary' : 'btn btn-primary';
      btn.textContent = registered ? '已报名' : '报名参加';
      btn.disabled = registered || state.busy;
      btn.setAttribute('data-id', String(act.id));
      btn.addEventListener('click', function () {
        handleRegister(act.id, btn);
      });
      actions.appendChild(btn);

      card.appendChild(actions);
      dom.list.appendChild(card);
    });
  }

  function appendMeta(dl, label, value) {
    var dt = document.createElement('dt');
    dt.textContent = label;
    var dd = document.createElement('dd');
    dd.className = 'numeric';
    dd.textContent = value;
    dl.appendChild(dt);
    dl.appendChild(dd);
  }

  function renderMyRegistrations() {
    if (!dom.mine) return;
    Api.clearChildren(dom.mine);

    if (!state.myRegistrations.length) {
      var p = document.createElement('p');
      p.className = 'hint';
      p.textContent = '你还没有报名任何活动。';
      dom.mine.appendChild(p);
      return;
    }

    var table = document.createElement('table');
    table.className = 'table';

    var thead = document.createElement('thead');
    var headRow = document.createElement('tr');
    ['活动名称', '状态', '报名时间'].forEach(function (label) {
      var th = document.createElement('th');
      th.scope = 'col';
      th.textContent = label;
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    var tbody = document.createElement('tbody');
    state.myRegistrations.forEach(function (item) {
      var tr = document.createElement('tr');

      var tdTitle = document.createElement('td');
      tdTitle.textContent = item.title || ('活动 #' + item.activity_id);
      tr.appendChild(tdTitle);

      var tdStatus = document.createElement('td');
      tdStatus.appendChild(makeBadge(item.status === 'registered' ? '已报名' : String(item.status || '—'), 'success'));
      tr.appendChild(tdStatus);

      var tdTime = document.createElement('td');
      tdTime.className = 'numeric';
      tdTime.textContent = formatTime(item.registered_at);
      tr.appendChild(tdTime);

      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    dom.mine.appendChild(table);
  }

  /* ---------- 数据加载 ---------- */

  function markButtonsBusy(busy) {
    state.busy = busy;
    var buttons = document.querySelectorAll('#activity-list button[data-id]');
    for (var i = 0; i < buttons.length; i++) {
      var id = Number(buttons[i].getAttribute('data-id'));
      buttons[i].disabled = busy || !!state.registeredIds[id];
    }
  }

  function loadMe() {
    return Api.get('/api/me', { redirectOn401: true }).then(function (res) {
      if (!res.ok) return null;
      state.me = res.data;
      return res.data;
    });
  }

  function loadPublished() {
    return Api.get('/api/activities/published').then(function (res) {
      if (!res.ok) {
        state.activities = [];
        renderActivities();
        showError(res.error);
        return false;
      }
      state.activities = Array.isArray(res.data) ? res.data : [];
      renderActivities();
      return true;
    });
  }

  function loadMyRegistrations() {
    return Api.get('/api/me/registrations').then(function (res) {
      if (!res.ok) {
        // 非学生角色（如负责人/管理员）访问本页：不显示“我的报名”
        if (res.status === 403) {
          state.myRegistrations = [];
          state.registeredIds = {};
          renderMyRegistrations();
          if (dom.mine) {
            Api.clearChildren(dom.mine);
            var p = document.createElement('p');
            p.className = 'hint';
            p.textContent = '当前账号不是学生角色，无法报名活动。';
            dom.mine.appendChild(p);
          }
          return false;
        }
        showError(res.error);
        return false;
      }

      state.myRegistrations = Array.isArray(res.data) ? res.data : [];
      state.registeredIds = {};
      state.myRegistrations.forEach(function (item) {
        if (item && item.activity_id !== undefined && item.activity_id !== null) {
          state.registeredIds[Number(item.activity_id)] = true;
        }
      });
      renderMyRegistrations();
      renderActivities();
      return true;
    });
  }

  /* ---------- 报名 ---------- */

  function handleRegister(activityId, btn) {
    if (state.busy) return;

    if (!state.me) {
      global.location.href = Api.LOGIN_PATH;
      return;
    }

    if (state.me.role !== 'student') {
      showError({
        message: '只有学生账号可以报名活动',
        fields: { role: '当前账号角色为 ' + state.me.role }
      });
      return;
    }

    btn.disabled = true;
    btn.textContent = '提交中…';
    markButtonsBusy(true);

    Api.post('/api/activities/' + encodeURIComponent(String(activityId)) + '/registrations', {}).then(function (res) {
      markButtonsBusy(false);

      if (res.ok) {
        state.registeredIds[Number(activityId)] = true;
        renderActivities();
        showSuccess('报名成功');
        loadMyRegistrations();
        return;
      }

      if (res.status === 409) {
        // 已报名：以服务端事实为准，刷新状态并提示
        state.registeredIds[Number(activityId)] = true;
        renderActivities();
        if (dom.message) {
          Api.renderError(dom.message, {
            message: res.error && res.error.message ? res.error.message : '你已报名该活动',
            fields: null
          });
        }
        loadMyRegistrations();
        return;
      }

      // 恢复按钮可用（未报名状态）
      btn.disabled = false;
      btn.textContent = '报名参加';
      showError(res.error);
    });
  }

  /* ---------- 启动 ---------- */

  function init() {
    collect();
    if (!dom.list) return;

    showLoading('正在加载活动列表…');
    renderActivities();

    loadMe().then(function () {
      return loadPublished();
    }).then(function (ok) {
      if (!ok) return null;
      return loadMyRegistrations();
    }).then(function () {
      if (dom.message) {
        if (state.activities.length) {
          Api.clearMessage(dom.message);
        } else if (!dom.message.firstChild) {
          Api.renderMessage(dom.message, '暂无已发布活动，请稍后再来查看。', 'info');
        }
      }
    }).catch(function () {
      showError({ message: '加载活动列表失败，请稍后重试', fields: null });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window);
