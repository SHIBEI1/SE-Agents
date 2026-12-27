/* static/api.js — 统一 fetch 封装
 *
 * 职责：
 *  - 统一 JSON 请求与响应解析（成功 {ok:true,data} / 失败 {ok:false,error}）
 *  - 401 时跳转 /login（除非调用方显式允许）
 *  - 422 时把 error.fields 逐条渲染到指定提示区
 *
 * 不引用任何第三方库，仅使用原生 fetch / DOM。
 */
(function (global) {
  'use strict';

  var LOGIN_PATH = '/login';

  /**
   * 构造带字段明细的错误对象。
   * @param {number} status
   * @param {object} errorPayload  形如 {code, message, fields}
   * @returns {object}
   */
  function makeApiError(status, errorPayload) {
    var err = {
      status: status,
      code: (errorPayload && errorPayload.code) || ('HTTP_' + status),
      message: (errorPayload && errorPayload.message) || ('请求失败（' + status + '）'),
      fields: (errorPayload && errorPayload.fields) || null
    };
    err.isApiError = true;
    return err;
  }

  /**
   * 通用请求：返回 {ok, status, data, error}。
   * 不抛出异常，便于页面分支处理；调用方需要时可自行判断。
   *
   * @param {string} method HTTP 方法
   * @param {string} url 请求地址
   * @param {object|null} body 请求体对象（GET/DELETE 可为 null）
   * @param {object} [options] { redirectOn401: boolean, credentials: 'same-origin' }
   * @returns {Promise<{ok:boolean,status:number,data:any,error:object|null}>}
   */
  function request(method, url, body, options) {
    var opts = options || {};
    var redirectOn401 = opts.redirectOn401 !== false;
    var init = {
      method: method,
      credentials: opts.credentials || 'same-origin',
      headers: { 'Accept': 'application/json' },
      cache: 'no-store'
    };

    if (body !== null && body !== undefined && method !== 'GET' && method !== 'HEAD') {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }

    return fetch(url, init).then(function (resp) {
      var status = resp.status;
      return resp.text().then(function (text) {
        var payload = null;
        if (text) {
          try {
            payload = JSON.parse(text);
          } catch (e) {
            payload = null;
          }
        }

        // 401：未登录/会话过期
        if (status === 401) {
          if (redirectOn401) {
            global.location.href = LOGIN_PATH;
          }
          return {
            ok: false,
            status: status,
            data: null,
            error: makeApiError(status, payload && payload.error)
          };
        }

        // 成功 envelope
        if (payload && payload.ok === true) {
          return { ok: true, status: status, data: payload.data, error: null };
        }

        // 失败 envelope 或非 JSON 响应
        var errPayload = payload && payload.error ? payload.error : null;
        if (!errPayload) {
          errPayload = { code: 'HTTP_' + status, message: '请求失败（' + status + '）' };
        }
        return {
          ok: false,
          status: status,
          data: null,
          error: makeApiError(status, errPayload)
        };
      });
    }).catch(function (networkErr) {
      // 网络中断 / 服务不可达
      return {
        ok: false,
        status: 0,
        data: null,
        error: {
          isApiError: true,
          code: 'NETWORK_ERROR',
          message: '网络异常，请检查服务是否可用后重试',
          fields: null
        }
      };
    });
  }

  function get(url, options) {
    return request('GET', url, null, options);
  }

  function post(url, body, options) {
    return request('POST', url, body === undefined ? {} : body, options);
  }

  function put(url, body, options) {
    return request('PUT', url, body === undefined ? {} : body, options);
  }

  /**
   * 把 error.fields 逐条拼成可读文本（多字段拼接）。
   * @param {object|null} error
   * @returns {string}
   */
  function describeFields(error) {
    if (!error || !error.fields) return '';
    var fields = error.fields;
    var parts = [];
    // error.fields 可能是 {field: message} 或 {field: [msg, ...]}
    Object.keys(fields).forEach(function (key) {
      var val = fields[key];
      if (Array.isArray(val)) {
        val.forEach(function (msg) {
          parts.push(key + '：' + String(msg));
        });
      } else if (val !== null && val !== undefined && String(val) !== '') {
        parts.push(key + '：' + String(val));
      }
    });
    return parts.join('；');
  }

  /**
   * 生成错误说明文本：优先包含字段明细，避免吞掉 422 error.fields。
   * @param {object|null} error
   * @returns {string}
   */
  function describeError(error) {
    if (!error) return '操作失败，请重试';
    var base = error.message || '操作失败，请重试';
    var fieldText = describeFields(error);
    if (fieldText) {
      return base + '（' + fieldText + '）';
    }
    return base;
  }

  /**
   * 在指定容器内渲染错误信息；422 时逐条渲染字段错误。
   * @param {HTMLElement|string} target 元素或元素 id
   * @param {object|null} error
   */
  function renderError(target, error) {
    var el = typeof target === 'string' ? document.getElementById(target) : target;
    if (!el) return;

    // 清空
    while (el.firstChild) el.removeChild(el.firstChild);

    if (!error) {
      el.classList.remove('is-error');
      el.hidden = true;
      return;
    }

    el.hidden = false;
    el.classList.add('is-error');

    var summary = document.createElement('div');
    summary.className = 'error-summary';
    summary.textContent = error.message || '操作失败，请重试';
    el.appendChild(summary);

    var fieldText = describeFields(error);
    if (fieldText) {
      var list = document.createElement('ul');
      list.className = 'error-fields';
      Object.keys(error.fields).forEach(function (key) {
        var val = error.fields[key];
        if (Array.isArray(val)) {
          val.forEach(function (msg) {
            var li = document.createElement('li');
            li.textContent = key + '：' + String(msg);
            list.appendChild(li);
          });
        } else if (val !== null && val !== undefined && String(val) !== '') {
          var li2 = document.createElement('li');
          li2.textContent = key + '：' + String(val);
          list.appendChild(li2);
        }
      });
      el.appendChild(list);
    }
  }

  /**
   * 渲染纯文本提示（成功/信息），不依赖 error 结构。
   * @param {HTMLElement|string} target
   * @param {string} message
   * @param {string} [kind] 'success' | 'info' | 'error'
   */
  function renderMessage(target, message, kind) {
    var el = typeof target === 'string' ? document.getElementById(target) : target;
    if (!el) return;
    while (el.firstChild) el.removeChild(el.firstChild);
    if (!message) {
      el.hidden = true;
      el.className = '';
      return;
    }
    el.hidden = false;
    el.className = 'message ' + (kind ? ('message-' + kind) : 'message-info');
    el.textContent = message;
  }

  /**
   * 清空提示区。
   */
  function clearMessage(target) {
    renderMessage(target, '', 'info');
  }

  /**
   * 安全生成列表文本（无 HTML 注入风险）。
   */
  function clearChildren(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  global.Api = {
    request: request,
    get: get,
    post: post,
    put: put,
    describeError: describeError,
    describeFields: describeFields,
    renderError: renderError,
    renderMessage: renderMessage,
    clearMessage: clearMessage,
    clearChildren: clearChildren,
    LOGIN_PATH: LOGIN_PATH
  };
})(window);
