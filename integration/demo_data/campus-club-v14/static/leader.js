/* static/leader.js — 负责人活动管理页逻辑
 *
 * 依赖：window.Api（static/api.js）
 * 页面：templates/leader_activities.html
 *
 * 职责：
 *  - 加载本人活动列表（GET /api/activities/mine）
 *  - 创建草稿（POST /api/activities）/ 编辑本人活动（PUT /api/activities/{id}）
 *  - 发布本人活动（POST /api/activities/{id}/publish）
 *  - 422 时逐条渲染 error.fields 到 #activity-error
 *  - 列表项点击编辑回填表单；URL 含 /leader/activities/{id} 时自动回填
 */
(function (global) {
  'use strict';

  var Api = global.Api;
  if (!Api) return;

  var el = {
    list: document.getElementById('leader-activity-list'),
    form: document.getElementById('activity-form'),
    id: document.getElementById('activity-id'),
    title: document.getElementById('activity-title'),
    startsAt: document.getElementById('activity-starts-at'),
    location: document.getElementById('activity-location'),
    description: document.getElementById('activity-description'),
    error: document.getElementById('activity-error'),
    message: document.getElementById('leader-message'),
    save: document.getElementById('activity-save'),
    reset: document.getElementById('activity-reset')
  };

  var savedActivities = [];

  function showMessage(text, kind) {
    Api.renderMessage(el.message, text || '', kind || 'info');
  }

  function showError(error) {
    Api.renderError(el.error, error);
  }

  function clearError() {
    Api.renderError(el.error, null);
  }

  function setBusy(busy) {
    if (el.save) el.save.disabled = !!busy;
    if (el.reset) el.reset.disabled = !!busy;
  }

  /**
   * 把 ISO 时间文本（2026-05-01T09:00:00）转为 datetime-local 输入框所需格式（2026-05-01T09:00）。
   */
  function toInputDateTime(value) {
    if (!value) return '';
    var text = String(value).trim();
    // 已是 datetime-local 可接受格式
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(text)) return text;
    var m = text.match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
    if (m) return m[1] + 'T' + m[2];
    return text;
  }

  /**
   * 把 datetime-local 输入值（2026-05-01T09:00）转为后端可解析的 ISO 文本。
   */
  function fromInputDateTime(value) {
    var text = String(value || '').trim();
    if (!text) return '';
    if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(text)) return text + ':00';
    return text;
  }

  function formatTime(value) {
    if (!value) return '—';
    var text = String(value).trim();
    var m = text.match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
    if (m) return m[1] + ' ' + m[2];
    return text;
  }

  function statusBadge(status) {
    var span = document.createElement('span');
    if (status === 'published') {
      span.className = 'badge badge-success';
      span.textContent = '已发布';
    } else {
      span.className = 'badge badge-warning';
      span.textContent = '草稿';
    }
    return span;
  }

  /**
   * 渲染本人活动列表。
   */
  function renderList(activities) {
    var container = el.list;
    if (!container) return;
    Api.clearChildren(container);

    if (!activities || activities.length === 0) {
      var empty = document.createElement('p');
      empty.className = 'empty';
      empty.textContent = '暂无活动，请在下方表单创建第一个活动草稿。';
      container.appendChild(empty);
      return;
    }

    activities.forEach(function (act) {
      var card = document.createElement('article');
      card.className = 'card activity-card';
      card.setAttribute('data-id', String(act.id));

      var head = document.createElement('div');
      head.className = 'activity-card-head';

      var title = document.createElement('h3');
      title.className = 'card-title';
      title.textContent = act.title || '（未命名活动）';
      head.appendChild(title);
      head.appendChild(statusBadge(act.status));
      card.appendChild(head);

      var meta = document.createElement('dl');
      meta.className = 'meta-grid';
      appendMeta(meta, '时间', formatTime(act.starts_at));
      appendMeta(meta, '地点', act.location || '—');
      card.appendChild(meta);

      if (act.description) {
        var desc = document.createElement('p');
        desc.className = 'activity-desc';
        desc.textContent = act.description;
        card.appendChild(desc);
      }

      var actions = document.createElement('div');
      actions.className = 'card-actions';

      var editBtn = document.createElement('button');
      editBtn.type = 'button';
      editBtn.className = 'btn btn-secondary';
      editBtn.textContent = '编辑';
      editBtn.addEventListener('click', function () {
        fillForm(act);
        if (el.title) el.title.focus();
      });
      actions.appendChild(editBtn);

      if (act.status !== 'published') {
        var publishBtn = document.createElement('button');
        publishBtn.type = 'button';
        publishBtn.className = 'btn btn-primary';
        publishBtn.textContent = '发布';
        publishBtn.addEventListener('click', function () {
          publishActivity(act, publishBtn);
        });
        actions.appendChild(publishBtn);
      }

      var rosterLink = document.createElement('a');
      rosterLink.className = 'btn btn-ghost';
      rosterLink.href = '/leader/activities/' + encodeURIComponent(String(act.id)) + '/roster';
      rosterLink.textContent = '查看名单';
      actions.appendChild(rosterLink);

      card.appendChild(actions);
      container.appendChild(card);
    });
  }

  function appendMeta(dl, label, value) {
    var dt = document.createElement('dt');
    dt.textContent = label;
    var dd = document.createElement('dd');
    dd.textContent = value;
    dd.className = 'tabular';
    dl.appendChild(dt);
    dl.appendChild(dd);
  }

  /**
   * 回填表单用于编辑。
   */
  function fillForm(act) {
    if (el.id) el.id.value = act && act.id !== undefined && act.id !== null ? String(act.id) : '';
    if (el.title) el.title.value = (act && act.title) || '';
    if (el.startsAt) el.startsAt.value = toInputDateTime(act && act.starts_at);
    if (el.location) el.location.value = (act && act.location) || '';
    if (el.description) el.description.value = (act && act.description) || '';
    clearError();
  }

  function resetForm() {
    fillForm(null);
    if (el.title) el.title.focus();
  }

  /**
   * 加载本人活动列表。
   */
  function loadActivities() {
    if (!el.list) return Promise.resolve([]);
    Api.clearChildren(el.list);
    var loading = document.createElement('p');
    loading.className = 'empty';
    loading.textContent = '正在加载我的活动…';
    el.list.appendChild(loading);

    return Api.get('/api/activities/mine').then(function (res) {
      if (!res.ok) {
        if (res.status === 401) return [];
        Api.clearChildren(el.list);
        var errBox = document.createElement('div');
        errBox.className = 'alert alert-danger';
        errBox.textContent = Api.describeError(res.error);
        el.list.appendChild(errBox);
        showMessage('加载活动列表失败：' + Api.describeError(res.error), 'error');
        return [];
      }
      savedActivities = Array.isArray(res.data) ? res.data : [];
      renderList(savedActivities);
      return savedActivities;
    });
  }

  /**
   * 发布活动。
   */
  function publishActivity(act, btn) {
    clearError();
    if (btn) btn.disabled = true;
    showMessage('正在发布「' + (act.title || '') + '」…', 'info');

    Api.post('/api/activities/' + encodeURIComponent(String(act.id)) + '/publish', {}).then(function (res) {
      if (btn) btn.disabled = false;
      if (!res.ok) {
        showError(res.error);
        showMessage('发布失败：' + Api.describeError(res.error), 'error');
        return;
      }
      showMessage('活动「' + ((res.data && res.data.title) || act.title || '') + '」已发布。', 'success');
      loadActivities().then(function (list) {
        // 若当前编辑的是该活动，同步状态
        if (el.id && String(el.id.value) === String(act.id) && res.data) {
          fillForm(res.data);
        }
        void list;
      });
    });
  }

  /**
   * 提交表单（创建或更新）。
   */
  function handleSubmit(event) {
    if (event) event.preventDefault();
    clearError();

    var payload = {
      title: el.title ? el.title.value.trim() : '',
      starts_at: el.startsAt ? fromInputDateTime(el.startsAt.value) : '',
      location: el.location ? el.location.value.trim() : '',
      description: el.description ? el.description.value.trim() : ''
    };

    var activityId = el.id ? String(el.id.value || '').trim() : '';
    setBusy(true);
    showMessage(activityId ? '正在保存修改…' : '正在创建草稿…', 'info');

    var req = activityId
      ? Api.put('/api/activities/' + encodeURIComponent(activityId), payload)
      : Api.post('/api/activities', payload);

    req.then(function (res) {
      setBusy(false);
      if (!res.ok) {
        if (res.status === 401) return;
        showError(res.error);
        showMessage('保存失败：' + Api.describeError(res.error), 'error');
        return;
      }
      var saved = res.data || {};
      fillForm(saved);
      showMessage(activityId ? '活动已更新。' : '草稿已创建，可继续编辑后发布。', 'success');
      loadActivities().then(function () {
        if (saved.id !== undefined && saved.id !== null && el.id) {
          el.id.value = String(saved.id);
        }
      });
    });
  }

  function bindEvents() {
    if (el.form) {
      el.form.addEventListener('submit', handleSubmit);
    }
    if (el.reset) {
      el.reset.addEventListener('click', function () {
        resetForm();
        showMessage('已清空表单，可新建活动草稿。', 'info');
      });
    }
  }

  /**
   * 若 URL 为 /leader/activities/{id} 直达编辑页，加载后回填对应活动。
   */
  function maybePrefillFromUrl(activities) {
    var path = global.location ? global.location.pathname : '';
    var m = path.match(/^\/leader\/activities\/(\d+)\/?$/);
    if (!m) return;
    var targetId = m[1];
    var found = null;
    (activities || []).forEach(function (act) {
      if (String(act.id) === targetId) found = act;
    });
    if (found) {
      fillForm(found);
    } else if (el.id && !el.id.value) {
      el.id.value = targetId;
    }
  }

  function init() {
    bindEvents();
    loadActivities().then(function (activities) {
      maybePrefillFromUrl(activities);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window);
