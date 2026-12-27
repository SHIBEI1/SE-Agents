/* static/roster_print.js
 * 打印视图逻辑：
 * 1) window.print 特性检测：仅当浏览器支持打印时显示 #btn-print，并绑定点击触发打印；
 * 2) 渲染打印时间到 #print-time，格式为 YYYY-MM-DD HH:mm（本地时间）；
 * 3) 保证打印内容与当前可见名单一致：由 roster.js 维护的可见名单数据驱动打印区域副本；
 * 4) 空名单时在打印区域显示空名单说明，不报错、不写库、不生成 PDF。
 *
 * 依赖：
 *   - DOM: #btn-print, #print-time, #print-activity-title, #print-area, #print-empty, #print-tbody
 *   - 可选：window.__rosterPrintState（由 roster.js 同步当前活动名称与可见名单）
 *   - 可选：window.__rosterVisibleRows（函数，返回当前可见行数组）
 */
(function () {
  'use strict';

  var PRINT_TIME_PLACEHOLDER = '---- -- -- --:--';

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  /** 格式化本地时间为 YYYY-MM-DD HH:mm */
  function formatPrintTime(date) {
    var d = date instanceof Date ? date : new Date();
    if (isNaN(d.getTime())) {
      d = new Date();
    }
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

  function byId(id) {
    return document.getElementById(id);
  }

  /** 渲染打印时间 */
  function renderPrintTime(date) {
    var el = byId('print-time');
    if (el) {
      el.textContent = formatPrintTime(date);
    }
    return el;
  }

  /** 安全地读取当前可见名单行 */
  function getVisibleRows() {
    if (typeof window.__rosterVisibleRows === 'function') {
      try {
        var rows = window.__rosterVisibleRows();
        if (Array.isArray(rows)) {
          return rows;
        }
      } catch (e) {
        /* 回退到 DOM 读取 */
      }
    }
    var tbody = byId('roster-tbody');
    if (!tbody) {
      return [];
    }
    var out = [];
    var trs = tbody.querySelectorAll('tr');
    for (var i = 0; i < trs.length; i++) {
      var tr = trs[i];
      if (tr.hasAttribute('data-hidden') || tr.style.display === 'none') {
        continue;
      }
      var cells = tr.querySelectorAll('td');
      var record = { username: '', display_name: '', registered_at: '' };
      if (cells.length >= 1) {
        record.username = (cells[0].textContent || '').trim();
      }
      if (cells.length >= 2) {
        record.display_name = (cells[1].textContent || '').trim();
      }
      if (cells.length >= 3) {
        record.registered_at = (cells[2].textContent || '').trim();
      }
      out.push(record);
    }
    return out;
  }

  function getActivityTitle() {
    if (window.__rosterPrintState && typeof window.__rosterPrintState.title === 'string') {
      return window.__rosterPrintState.title;
    }
    var h1 = byId('activity-title');
    if (h1 && h1.textContent) {
      return h1.textContent.trim();
    }
    return '活动报名名单';
  }

  function clearChildren(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function appendCell(tr, text, className) {
    var td = document.createElement('td');
    if (className) {
      td.className = className;
    }
    td.textContent = text;
    tr.appendChild(td);
  }

  /** 同步打印区域：活动名称、打印时间、当前可见名单/空名单说明 */
  function syncPrintArea(date) {
    var titleEl = byId('print-activity-title');
    if (titleEl) {
      titleEl.textContent = getActivityTitle();
    }

    renderPrintTime(date || new Date());

    var rows = getVisibleRows();

    var printTbody = byId('print-tbody');
    var printTable = byId('print-table');
    var printEmpty = byId('print-empty');

    if (printTable) {
      if (rows.length === 0) {
        printTable.setAttribute('hidden', 'hidden');
      } else {
        printTable.removeAttribute('hidden');
      }
    }
    if (printEmpty) {
      if (rows.length === 0) {
        printEmpty.removeAttribute('hidden');
      } else {
        printEmpty.setAttribute('hidden', 'hidden');
      }
    }

    if (printTbody) {
      clearChildren(printTbody);
      for (var i = 0; i < rows.length; i++) {
        var r = rows[i];
        var tr = document.createElement('tr');
        appendCell(tr, r.username || '', '');
        appendCell(tr, r.display_name || '', '');
        appendCell(tr, r.registered_at || '', 'num print-time-cell');
        printTbody.appendChild(tr);
      }
    }
  }

  /** 触发浏览器打印；打印前同步当前可见名单与打印时间 */
  function doPrint() {
    syncPrintArea(new Date());
    if (typeof window.print === 'function') {
      window.print();
    }
  }

  /** 特性检测显示打印按钮，并绑定点击事件（只绑定一次） */
  function setupPrintButton() {
    var btn = byId('btn-print');
    if (!btn) {
      return;
    }
    if (typeof window.print !== 'function') {
      btn.hidden = true;
      btn.setAttribute('aria-hidden', 'true');
      return;
    }
    btn.hidden = false;
    btn.removeAttribute('aria-hidden');
    if (btn.getAttribute('data-bound') === '1') {
      return;
    }
    btn.setAttribute('data-bound', '1');
    btn.addEventListener('click', function (ev) {
      if (ev && typeof ev.preventDefault === 'function') {
        ev.preventDefault();
      }
      doPrint();
    });
  }

  /** 初始化打印页：渲染打印时间、打印按钮与初始打印区域 */
  function initRosterPrint() {
    var timeEl = byId('print-time');
    if (timeEl && !timeEl.textContent) {
      timeEl.textContent = PRINT_TIME_PLACEHOLDER;
    }
    renderPrintTime(new Date());
    setupPrintButton();
    syncPrintArea(new Date());
  }

  /** 暴露给 roster.js 在列表渲染后同步打印区域 */
  window.syncRosterPrintArea = function () {
    syncPrintArea(new Date());
  };

  window.formatPrintTime = formatPrintTime;
  window.renderPrintTime = renderPrintTime;
  window.rosterPrint = {
    init: initRosterPrint,
    sync: syncPrintArea,
    print: doPrint,
    formatPrintTime: formatPrintTime
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initRosterPrint);
  } else {
    initRosterPrint();
  }
})();
