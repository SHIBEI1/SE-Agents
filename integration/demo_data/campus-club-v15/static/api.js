/* static/api.js — 统一 fetch 封装、错误展示与 toast 提示
   仅使用浏览器原生能力，无第三方依赖。
   约定：后端统一响应 {ok:true,data:...} / {ok:false,error:{code,message,fields?}}。 */
(function (global) {
  'use strict';

  var ERROR_MESSAGES = {
    '401 UNAUTHENTICATED': '请先登录后再操作',
    '403 FORBIDDEN': '无权执行该操作',
    '404 NOT_FOUND': '资源不存在或已被删除',
    '409 CONFLICT': '操作冲突，数据已存在',
    '422 VALIDATION_ERROR': '提交内容有误，请检查后再试',
    '400 BAD_REQUEST': '请求格式有误',
    '503 BUSY': '系统繁忙，请稍后重试',
    '500 INTERNAL_ERROR': '服务器内部错误，请稍后重试',
    'NETWORK_ERROR': '网络异常，请检查连接后重试'
  };

  function escapeHtml(value) {
    if (value === null || value === undefined) { return ''; }
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function makeError(code, message, fields, status) {
    var err = new Error(message || ERROR_MESSAGES[code] || '请求失败');
    err.code = code || 'UNKNOWN_ERROR';
    err.status = status || 0;
    err.fields = fields || null;
    return err;
  }

  function normalizeError(status, payload) {
    if (payload && typeof payload === 'object' && payload.error && typeof payload.error === 'object') {
      var e = payload.error;
      return makeError(
        e.code || ('HTTP_' + status),
        e.message || ERROR_MESSAGES[e.code] || ('请求失败（HTTP ' + status + '）'),
        e.fields || null,
        status
      );
    }
    if (status >= 500) {
      return makeError('500 INTERNAL_ERROR', ERROR_MESSAGES['500 INTERNAL_ERROR'], null, status);
    }
    return makeError('HTTP_' + status, '请求失败（HTTP ' + status + '）', null, status);
  }

  /**
   * 统一请求：自动处理 JSON、错误归一化与 401 跳转。
   * options: { method, body, headers, redirectOn401 }
   */
  function request(url, options) {
    var opts = options || {};
    var method = (opts.method || 'GET').toUpperCase();
    var headers = { 'Accept': 'application/json' };
    if (opts.headers && typeof opts.headers === 'object') {
      Object.keys(opts.headers).forEach(function (k) { headers[k] = opts.headers[k]; });
    }
    var init = { method: method, headers: headers, credentials: 'same-origin' };
    if (opts.body !== undefined && opts.body !== null && method !== 'GET' && method !== 'HEAD') {
      if (typeof opts.body === 'string') {
        init.body = opts.body;
      } else {
        headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(opts.body);
      }
    }

    return fetch(url, init).then(function (response) {
      var status = response.status;
      return response.text().then(function (text) {
        var payload = null;
        if (text) {
          try { payload = JSON.parse(text); } catch (e) { payload = null; }
        }
        if (response.ok && payload && payload.ok === true) {
          return payload.data;
        }
        if (response.ok && payload === null) {
          return text;
        }
        throw normalizeError(status, payload);
      });
    }).catch(function (err) {
      if (err && err.code) { throw err; }
      throw makeError('NETWORK_ERROR', ERROR_MESSAGES['NETWORK_ERROR'], null, 0);
    });
  }

  function get(url, options) {
    var o = options ? Object.assign({}, options) : {};
    o.method = 'GET';
    return request(url, o);
  }

  function post(url, body, options) {
    var o = options ? Object.assign({}, options) : {};
    o.method = 'POST';
    o.body = body === undefined ? null : body;
    return request(url, o);
  }

  function put(url, body, options) {
    var o = options ? Object.assign({}, options) : {};
    o.method = 'PUT';
    o.body = body === undefined ? null : body;
    return request(url, o);
  }

  /**
   * 将错误对象转为可读文本，包含 422 的 error.fields 逐字段信息。
   */
  function describeError(err) {
    if (!err) { return '请求失败，请稍后重试'; }
    var parts = [];
    var base = err.message || ERROR_MESSAGES[err.code] || '请求失败，请稍后重试';
    if (err.code && err.code !== 'UNKNOWN_ERROR') {
      parts.push('[' + err.code + '] ' + base);
    } else {
      parts.push(base);
    }
    var fields = err.fields;
    if (fields && typeof fields === 'object') {
      var keys = Object.keys(fields);
      keys.forEach(function (key) {
        var value = fields[key];
        if (Array.isArray(value)) {
          value.forEach(function (item) {
            parts.push(fieldLabel(key) + '：' + String(item));
          });
        } else if (value !== null && value !== undefined && String(value) !== '') {
          parts.push(fieldLabel(key) + '：' + String(value));
        }
      });
    }
    return parts.join('；');
  }

  var FIELD_LABELS = {
    username: '用户名',
    password: '密码',
    role: '角色',
    display_name: '显示姓名',
    title: '活动名称',
    starts_at: '活动时间',
    location: '活动地点',
    description: '活动说明',
    activity_id: '活动标识'
  };

  function fieldLabel(key) {
    return FIELD_LABELS[key] || key;
  }

  /**
   * 在指定容器内渲染错误（含 422 字段错误列表）。
   * container: 元素或选择器字符串。渲染后移除 hidden 类。
   */
  function renderError(container, err) {
    var box = typeof container === 'string' ? document.querySelector(container) : container;
    if (!box) { return; }
    var title = (err && err.code) ? ('提交失败（' + err.code + '）') : '提交失败';
    var message = (err && err.message) ? err.message : '请求失败，请稍后重试';
    var fields = (err && err.fields && typeof err.fields === 'object') ? err.fields : null;

    var html = '';
    html += '<div class="error-title">' + escapeHtml(title) + '</div>';
    html += '<p class="error-message">' + escapeHtml(message) + '</p>';
    if (fields) {
      var items = [];
      Object.keys(fields).forEach(function (key) {
        var value = fields[key];
        if (Array.isArray(value)) {
          value.forEach(function (item) {
            items.push('<li><strong>' + escapeHtml(fieldLabel(key)) + '</strong>：' + escapeHtml(String(item)) + '</li>');
          });
        } else if (value !== null && value !== undefined && String(value) !== '') {
          items.push('<li><strong>' + escapeHtml(fieldLabel(key)) + '</strong>：' + escapeHtml(String(value)) + '</li>');
        }
      });
      if (items.length > 0) {
        html += '<ul class="error-fields">' + items.join('') + '</ul>';
      }
    }
    box.innerHTML = html;
    box.classList.remove('hidden');
    box.hidden = false;
    box.classList.add('error-box', 'alert-error');
    box.setAttribute('role', 'alert');
  }

  function clearError(container) {
    var box = typeof container === 'string' ? document.querySelector(container) : container;
    if (!box) { return; }
    box.innerHTML = '';
    box.classList.add('hidden');
    box.hidden = true;
  }

  var toastTimer = null;

  function showToast(message, kind) {
    if (!message) { return; }
    var el = document.getElementById('toast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'toast';
      el.className = 'toast';
      el.setAttribute('role', 'status');
      el.setAttribute('aria-live', 'polite');
      document.body.appendChild(el);
    }
    el.className = 'toast';
    if (kind === 'success') { el.classList.add('toast-success'); }
    else if (kind === 'error') { el.classList.add('toast-error'); }
    else if (kind === 'warning') { el.classList.add('toast-warning'); }
    el.textContent = String(message);
    el.classList.remove('hidden');
    el.hidden = false;
    if (toastTimer) { clearTimeout(toastTimer); }
    toastTimer = setTimeout(function () {
      el.classList.add('hidden');
      el.hidden = true;
    }, 3200);
  }

  /**
   * 401 统一跳转（仅在显式传入跳转目标时执行）。
   */
  function handleUnauthenticated(err, redirectTo) {
    if (err && (err.status === 401 || err.code === '401 UNAUTHENTICATED')) {
      if (redirectTo) { global.location.href = redirectTo; }
      return true;
    }
    return false;
  }

  global.CampusApi = {
    ERROR_MESSAGES: ERROR_MESSAGES,
    FIELD_LABELS: FIELD_LABELS,
    request: request,
    get: get,
    post: post,
    put: put,
    escapeHtml: escapeHtml,
    fieldLabel: fieldLabel,
    describeError: describeError,
    renderError: renderError,
    clearError: clearError,
    showToast: showToast,
    handleUnauthenticated: handleUnauthenticated
  };
})(window);
