const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { createContext, runInContext } = require('node:vm');

const markup = readFileSync(join(__dirname, '..', 'order-kiosk.html'), 'utf8');
const source = markup.match(/<script>([\s\S]*?)<\/script>/)[1];

class Element extends EventTarget {
  constructor() {
    super();
    this.children = [];
    this.dataset = {};
    this.style = {};
    this.value = '';
    this.textContent = '';
    this.disabled = false;
    this.hidden = true;
    const classes = new Set();
    this.classList = {
      add: key => classes.add(key),
      remove: key => classes.delete(key),
      contains: key => classes.has(key),
      toggle: (key, present) => present ? classes.add(key) : classes.delete(key)
    };
    this.badge = { textContent: '' };
  }

  set innerHTML(html) {
    this.children = [];
    this.html = html;
  }

  appendChild(node) {
    this.children.push(node);
  }

  querySelector(selector) {
    if (selector === '.dish-qty-badge') return this.badge;
    const match = selector.match(/^\[data-id="(.*)"\]$/);
    return match ? this.children.find(child => child.dataset.id === match[1]) : null;
  }

  focus() {}
  reportValidity() {}

  dispatch(name, props = {}) {
    const event = Object.assign(new Event(name), props);
    this.dispatchEvent(event);
    if (name === 'click') this.onclick?.(event);
  }

  click() {
    if (!this.disabled) this.dispatch('click', { detail: 1 });
  }
}

function loadKiosk(printResult) {
  const elements = new Map([...markup.matchAll(/\bid="([^"]+)"/g)].map(match => [match[1], new Element()]));
  const timers = new Map();
  const renderedLines = [];
  const downloads = [];
  const pdfs = [];
  let nextTimer = 0;
  let printCalls = 0;
  const document = new Element();
  document.getElementById = id => elements.get(id);
  document.querySelector = () => new Element();
  document.body = new Element();
  document.createElement = tag => {
    const element = new Element();
    if (tag === 'a') {
      element.click = () => downloads.push(element.download);
      element.remove = () => {};
    }
    if (tag === 'canvas') {
      element.getContext = () => ({
        measureText: value => ({ width: Array.from(value).length * 26 }),
        fillRect() {},
        fillText: value => renderedLines.push(value)
      });
      element.toDataURL = () => 'data:image/jpeg;base64,/9j/2Q==';
    }
    return element;
  };
  const window = new Element();
  window.print = () => {
    printCalls += 1;
    if (printResult === 'available') window.dispatch('beforeprint');
    return printResult === 'unavailable' ? false : undefined;
  };
  const context = createContext({
    document, window, Blob, atob,
    URL: { createObjectURL: blob => (pdfs.push(blob), 'blob:receipt'), revokeObjectURL() {} },
    setTimeout: (fn, delay) => (timers.set(++nextTimer, { fn, delay }), nextTimer),
    clearTimeout: id => timers.delete(id)
  });
  runInContext(source, context);
  document.dispatch('DOMContentLoaded');
  const get = id => elements.get(id);
  const card = (index = 0) => get('dishes-grid').children[index];
  const advance = delay => {
    for (const [id, task] of [...timers]) {
      if (task.delay === delay) {
        timers.delete(id);
        task.fn();
      }
    }
  };
  const input = (value, id = 'table-input') => {
    get(id).value = value;
    get(id).dispatch('input');
  };
  const hold = (index = 0) => {
    card(index).dispatch('pointerdown', { button: 0 });
    advance(500);
    card(index).dispatch('pointerup');
    card(index).click();
  };
  const confirm = () => get('submit-btn').click();
  const submit = () => get('btn-confirm-submit').click();
  const order = () => { input('a1'); card().click(); confirm(); submit(); };
  return { get, card, advance, input, hold, confirm, submit, order, document,
    renderedLines, downloads, pdfs, printCalls: () => printCalls };
}

test('归一化字母和数字桌号，拦截无效输入', () => {
  const app = loadKiosk();
  app.card().click();
  for (const [input, expected] of [[' a1 ', 'A01'], ['3', '03'], ['B05', 'B05']]) {
    app.input(input);
    assert.equal(app.get('preview-table').textContent, expected);
    assert.equal(app.get('submit-btn').disabled, false);
  }
  app.input('3楼');
  assert.equal(app.get('preview-table').textContent, '—');
  assert.equal(app.get('submit-btn').disabled, true);
});

test('点击菜品累加数量，更新徽标和总价', () => {
  const app = loadKiosk();
  assert.equal(app.get('dishes-grid').children.length, 8);
  app.card().click();
  app.card().click();
  app.card(1).click();
  assert.equal(app.card().badge.textContent, 2);
  assert.equal(app.get('preview-total').textContent, '总计：¥98.00');
});

test('长按编辑数量和备注，保存后关闭且不会误加菜', () => {
  const app = loadKiosk();
  app.card().click();
  app.hold();
  assert.equal(app.get('edit-overlay').classList.contains('active'), true);
  assert.equal(Number(app.get('edit-qty').value), 1);
  app.input('3', 'edit-qty');
  app.input('微辣', 'edit-note');
  app.get('btn-edit-save').click();
  assert.equal(app.get('edit-overlay').classList.contains('active'), false);
  assert.equal(app.card().badge.textContent, 3);
  assert.equal(app.get('preview-items').children[0].children[0].textContent, '（微辣）');
});

test('保存零数量会移除菜品，空单无法提交', () => {
  const app = loadKiosk();
  app.input('3');
  app.confirm();
  assert.equal(app.get('confirm-overlay').classList.contains('active'), false);
  app.card().click();
  app.hold();
  app.input('0', 'edit-qty');
  app.get('btn-edit-save').click();
  assert.equal(app.get('preview-items').children.length, 0);
  assert.equal(app.get('preview-total').textContent, '总计：¥0.00');
  assert.equal(app.get('submit-btn').disabled, true);
});

test('Esc 关闭编辑或取消确认，当前订单仍可提交', () => {
  const app = loadKiosk();
  app.input('A1');
  app.card().click();
  app.hold();
  app.document.dispatch('keydown', { key: 'Escape' });
  assert.equal(app.get('edit-overlay').classList.contains('active'), false);
  app.confirm();
  app.document.dispatch('keydown', { key: 'Escape' });
  assert.equal(app.get('confirm-overlay').classList.contains('active'), false);
  assert.equal(app.get('submit-btn').disabled, false);
  assert.equal(app.card().badge.textContent, 1);
});

test('确认只提交一次，保留含四要素的凭证并清空点餐区', () => {
  const app = loadKiosk('available');
  app.input('a1');
  app.card().click();
  app.hold();
  app.input('微辣', 'edit-note');
  app.get('btn-edit-save').click();
  app.confirm();
  app.submit();
  app.submit();
  app.advance(3000);
  assert.equal(app.printCalls(), 1);
  assert.equal(app.downloads.length, 0);
  assert.equal(app.get('receipt-page').hidden, false);
  assert.equal(app.get('receipt-table-id').textContent, 'A01');
  assert.equal(app.get('receipt-items').children[0].textContent, '宫保鸡丁 ×1');
  assert.equal(app.get('receipt-items').children[0].children[0].textContent, '备注：微辣');
  assert.match(app.get('receipt-timestamp').textContent, /^\d{4}-\d\d-\d\d \d\d:\d\d$/);
  assert.equal(app.get('table-input').value, '');
  assert.equal(app.get('submit-btn').disabled, true);
});

test('打印明确失败时下载离线 PDF，渲染真实凭证内容', async () => {
  const app = loadKiosk('unavailable');
  app.order();
  assert.match(app.downloads[0], /^ORDER_A01_\d{8}_\d{4}\.pdf$/);
  assert.ok(app.renderedLines.includes('桌号：A01'));
  assert.ok(app.renderedLines.includes('宫保鸡丁 ×1'));
  assert.equal(app.pdfs[0].type, 'application/pdf');
  assert.match(await app.pdfs[0].text(), /^%PDF-1\.4/);
  assert.equal(app.get('receipt-page').hidden, false);
});

test('未触发 beforeprint 时回退 PDF，仍可手动下载', () => {
  const app = loadKiosk();
  app.order();
  assert.equal(app.downloads.length, 0);
  app.advance(3000);
  assert.equal(app.downloads.length, 1);
  app.get('download-receipt').click();
  assert.equal(app.downloads.length, 2);
});
