/* static/leader_activities.js — 负责人活动管理页交互
   依赖：/static/api.js（window.CampusApi）。
   接口：GET /api/activities/mine、POST /api/activities、PUT /api/activities/{id}、
        POST /api/activities/{id}/publish。
   DOM：#activity-form、#activity-list、#field-errors、#btn-create、#btn-save、
        #btn-publish、#btn-reset、#title、#starts-at、#location、#description、
        #loading-state、#empty-state、#toast。 */
(function (global) {
  'use strict';

  var Api = global.CampusApi;

  var SELECTED_BADGE = 'badge badge-published';
  var PUBLISHED_CLASS = 'activity-item selected';

  var state = {
    activities: [],
    selectedId: null,
    busy: false,
    loaded: false
  };

  function $(id) { return document.getElementById(id); }

  function els() {
    return {
      form: $('activity-form'),
      list: $('activity-list'),
      fieldErrors: $('field-errors'),
      btnCreate: $('btn-create'),
      btnSave: $('btn-save'),
      btnPublish: $('btn-publish'),
      btnReset: $('btn-reset'),
      title: $('title'),
      startsAt: $('starts-at'),
      location: $('location'),
      description: $('description'),
      loading: $('loading-state'),
      empty: $('empty-state')
    };
  }

  function showLoading(visible) {
    var e = els();
    if (e.loading) { e.loading.hidden = !visible; }
  }

  function showEmpty(visible) {
    var e = els();
    if (e.empty) { e.empty.hidden = !visible; }
  }

  function renderFieldErrors(err) {
    var box = els().fieldErrors;
    if (!box) { return; }
    if (!err) {
      box.innerHTML = '';
      return;
    }
    Api.renderError(box, err);
  }

  function clearFieldErrors() {
    var box = els().fieldErrors;
    if (!box) { return; }
    box.innerHTML = '';
  }

  function setBusy(busy) {
    state.busy = busy;
    refreshButtons();
  }

  function refreshButtons() {
    var e = els();
    var selected = findActivity(state.selectedId);
    var hasSelected = !!selected;
    var locked = state.busy;

    if (e.btnCreate) { e.btnCreate.disabled = locked; }
    if (e.btnSave) { e.btnSave.disabled = locked || !hasSelected; }
    if (e.btnPublish) {
      e.btnPublish.disabled = locked || !hasSelected || selected.status === 'published';
    }
    if (e.btnReset) { e.btnReset.disabled = locked; }
  }

  function findActivity(id) {
    if (id === null || id === undefined) { return null; }
    for (var i = 0; i < state.activities.length; i += 1) {
      if (String(state.activities[i].id) === String(id)) { return state.activities[i]; }
    }
    return null;
  }

  function statusBadge(status) {
    if (status === 'published') {
      return '<span class="badge badge-published">已发布</span>';
    }
    return '<span class="badge badge-draft">草稿</span>';
  }

  function formatTime(value) {
    if (!value) { return '—'; }
    return String(value).replace('T', ' ').slice(0, 16);
  }

  function formValues() {
    var e = els();
    return {
      title: e.title ? e.title.value.trim() : '',
      starts_at: e.startsAt ? e.startsAt.value.trim() : '',
      location: e.location ? e.location.value.trim() : '',
      description: e.description ? e.description.value.trim() : ''
    };
  }

  function fillForm(activity) {
    var e = els();
    if (!activity) {
      clearForm();
      return;
    }
    if (e.title) { e.title.value = activity.title || ''; }
    if (e.startsAt) { e.startsAt.value = toLocalInput(activity.starts_at); }
    if (e.location) { e.location.value = activity.location || ''; }
    if (e.description) { e.description.value = activity.description || ''; }
  }

  function toLocalInput(value) {
    if (!value) { return ''; }
    var text = String(value);
    if (text.length >= 16) { return text.slice(0, 16); }
    return text;
  }

  function clearForm() {
    var e = els();
    if (e.title) { e.title.value = ''; }
    if (e.startsAt) { e.startsAt.value = ''; }
    if (e.location) { e.location.value = ''; }
    if (e.description) { e.description.value = ''; }
  }

  function selectActivity(id, options) {
    state.selectedId = id;
    var activity = findActivity(id);
    if (activity || !id) {
      fillForm(activity);
    }
    clearFieldErrors();
    renderList();
    refreshButtons();
    if (options && options.focusTitle) {
      var e = els();
      if (e.title) { e.title.focus(); }
    }
  }

  function renderList() {
    var e = els();
    if (!e.list) { return; }
    if (!state.activities.length) {
      e.list.innerHTML = '';
      return;
    }
    var html = '';
    state.activities.forEach(function (item) {
      var selected = String(item.id) === String(state.selectedId);
      var cls = selected ? PUBLISHED_CLASS : 'activity-item';
      html += '<li class="' + cls + '" data-id="' + Api.escapeHtml(item.id) + '">';
      html += '<h3>' + Api.escapeHtml(item.title) + '</h3>';
      html += '<div class="meta">';
      html += '<span>' + statusBadge(item.status) + '</span>';
      html += '<span>时间：' + Api.escapeHtml(formatTime(item.starts_at)) + '</span>';
      html += '<span>地点：' + Api.escapeHtml(item.location) + '</span>';
      html += '</div>';
      html += '<div class="actions">';
      html += '<button type="button" class="btn-select" data-action="select" data-id="' + Api.escapeHtml(item.id) + '">编辑</button>';
      html += '<a href="/leader/activities/' + Api.escapeHtml(item.id) + '/roster">查看名单</a>';
      if (item.status !== 'published') {
        html += '<button type="button" class="btn-publish-item" data-action="publish" data-id="' + Api.escapeHtml(item.id) + '">发布</button>';
      }
      html += '</div>';
      html += '</li>';
    });
    e.list.innerHTML = html;
  }

  function loadActivities() {
    showLoading(true);
    showEmpty(false);
    return Api.get('/api/activities/mine').then(function (data) {
      state.activities = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : []);
      state.loaded = true;
      showLoading(false);
      showEmpty(state.activities.length === 0);
      if (state.selectedId !== null && !findActivity(state.selectedId)) {
        state.selectedId = null;
        clearForm();
      }
      renderList();
      refreshButtons();
      return state.activities;
    }).catch(function (err) {
      showLoading(false);
      Api.handleUnauthenticated(err, '/login');
      renderFieldErrors(err);
      Api.showToast(Api.describeError(err), 'error');
      throw err;
    });
  }

  function handleCreate() {
    if (state.busy) { return; }
    var payload = formValues();
    clearFieldErrors();
    if (!payload.title || !payload.starts_at || !payload.location || !payload.description) {
      Api.showToast('请填写活动名称、时间、地点与说明', 'warning');
    }
    setBusy(true);
    Api.post('/api/activities', payload).then(function (created) {
      setBusy(false);
      Api.showToast('草稿已保存', 'success');
      state.selectedId = created && created.id !== undefined ? created.id : null;
      return loadActivities().then(function () {
        if (state.selectedId !== null) {
          fillForm(findActivity(state.selectedId));
          renderList();
          refreshButtons();
        }
      });
    }).catch(function (err) {
      setBusy(false);
      Api.handleUnauthenticated(err, '/login');
      renderFieldErrors(err);
      Api.showToast(Api.describeError(err), 'error');
    });
  }

  function handleSave() {
    if (state.busy) { return; }
    var activity = findActivity(state.selectedId);
    if (!activity) {
      Api.showToast('请先在列表中选择要编辑的活动', 'warning');
      return;
    }
    clearFieldErrors();
    setBusy(true);
    Api.put('/api/activities/' + encodeURIComponent(activity.id), formValues()).then(function (updated) {
      setBusy(false);
      Api.showToast('修改已保存', 'success');
      return loadActivities().then(function () {
        fillForm(findActivity(activity.id));
        renderList();
        refreshButtons();
      });
    }).catch(function (err) {
      setBusy(false);
      Api.handleUnauthenticated(err, '/login');
      renderFieldErrors(err);
      Api.showToast(Api.describeError(err), 'error');
    });
  }

  function publish(activityId) {
    if (state.busy) { return; }
    clearFieldErrors();
    setBusy(true);
    Api.post('/api/activities/' + encodeURIComponent(activityId) + '/publish', null).then(function () {
      setBusy(false);
      Api.showToast('活动已发布', 'success');
      return loadActivities().then(function () {
        if (state.selectedId !== null) {
          fillForm(findActivity(state.selectedId));
          renderList();
          refreshButtons();
        }
      });
    }).catch(function (err) {
      setBusy(false);
      Api.handleUnauthenticated(err, '/login');
      renderFieldErrors(err);
      Api.showToast(Api.describeError(err), 'error');
    });
  }

  function handlePublishSelected() {
    var activity = findActivity(state.selectedId);
    if (!activity) {
      Api.showToast('请先选择要发布的活动', 'warning');
      return;
    }
    if (activity.status === 'published') {
      Api.showToast('该活动已发布', 'warning');
      return;
    }
    publish(activity.id);
  }

  function handleListClick(event) {
    var target = event.target;
    while (target && target !== event.currentTarget) {
      if (target.getAttribute && target.getAttribute('data-action')) {
        var action = target.getAttribute('data-action');
        var id = target.getAttribute('data-id');
        if (action === 'select') {
          selectActivity(id, { focusTitle: true });
        } else if (action === 'publish') {
          publish(id);
        }
        event.preventDefault();
        return;
      }
      target = target.parentNode;
    }
    var li = event.target.closest ? event.target.closest('[data-id]') : null;
    if (li && li.getAttribute('data-id')) {
      selectActivity(li.getAttribute('data-id'));
    }
  }

  function handleReset() {
    state.selectedId = null;
    clearForm();
    clearFieldErrors();
    renderList();
    refreshButtons();
    var e = els();
    if (e.title) { e.title.focus(); }
  }

  function bind() {
    var e = els();
    if (e.btnCreate) { e.btnCreate.addEventListener('click', handleCreate); }
    if (e.btnSave) { e.btnSave.addEventListener('click', handleSave); }
    if (e.btnPublish) { e.btnPublish.addEventListener('click', handlePublishSelected); }
    if (e.btnReset) { e.btnReset.addEventListener('click', handleReset); }
    if (e.list) { e.list.addEventListener('click', handleListClick); }
    if (e.form) {
      e.form.addEventListener('submit', function (evt) { evt.preventDefault(); handleCreate(); });
    }
  }

  function init() {
    bind();
    refreshButtons();
    loadActivities();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  global.LeaderActivities = {
    reload: loadActivities,
    state: state
  };
})(window);
