// 自动化验证：在 Node 中直接运行 `node tests/unit-check.js`
// 仅使用 Node 内置模块与相对路径静态 import，不依赖浏览器全局或打包工具。

import assert from 'node:assert/strict';
import { generateQuestions, canGenerate, normalizeOperators } from '../js/quiz-generator.js';
import { createRoundState, validateAnswer, TOTAL_QUESTIONS } from '../js/round-state.js';

let passed = 0;
const failures = [];

function check(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`PASS  ${name}`);
  } catch (error) {
    failures.push({ name, error });
    console.log(`FAIL  ${name}\n      ${error.message}`);
  }
}

function pairKey(q) {
  return `${q.operator}|${q.left}|${q.right}`;
}

function assertQuestionInRange(q) {
  assert.equal(typeof q.left, 'number');
  assert.equal(typeof q.right, 'number');
  assert.equal(typeof q.answer, 'number');
  assert.ok(Number.isInteger(q.left) && Number.isInteger(q.right) && Number.isInteger(q.answer));
  switch (q.operator) {
    case '+':
      assert.ok(q.left >= 0 && q.left <= 20, `加法加数越界 left=${q.left}`);
      assert.ok(q.right >= 0 && q.right <= 20, `加法加数越界 right=${q.right}`);
      assert.equal(q.answer, q.left + q.right);
      break;
    case '-':
      assert.ok(q.left >= 0 && q.left <= 20, `减法被减数越界 left=${q.left}`);
      assert.ok(q.right >= 0, `减法出现负减数 right=${q.right}`);
      assert.ok(q.right <= q.left, `减法出现负数 right=${q.right} > left=${q.left}`);
      assert.equal(q.answer, q.left - q.right);
      assert.ok(q.answer >= 0);
      break;
    case '*':
      assert.ok(q.left >= 0 && q.left <= 9, `乘法乘数越界 left=${q.left}`);
      assert.ok(q.right >= 0 && q.right <= 9, `乘法乘数越界 right=${q.right}`);
      assert.equal(q.answer, q.left * q.right);
      break;
    case '/':
      assert.ok(q.right >= 1 && q.right <= 9, `除法除数越界 right=${q.right}`);
      assert.notEqual(q.right, 0, '除法除数不得为 0');
      assert.ok(Number.isInteger(q.left / q.right), `除法必须整除 left=${q.left} right=${q.right}`);
      assert.ok(q.answer >= 0 && q.answer <= 9, `除法商越界 answer=${q.answer}`);
      assert.equal(q.left, q.right * q.answer);
      break;
    default:
      throw new Error(`未知运算 ${q.operator}`);
  }
}

function makeQuestions(spec) {
  return spec.map(([operator, left, right, answer], i) => ({
    id: i + 1,
    operator,
    left,
    right,
    answer,
  }));
}

const SAMPLE_QUESTIONS = makeQuestions([
  ['+', 3, 4, 7],
  ['-', 9, 5, 4],
  ['*', 2, 6, 12],
  ['/', 8, 2, 4],
  ['+', 10, 20, 30],
  ['-', 0, 0, 0],
  ['*', 0, 9, 0],
  ['/', 0, 5, 0],
  ['+', 1, 1, 2],
  ['-', 20, 20, 0],
]);

// ---------- 题目生成 ----------

check('每轮生成 10 道题（默认题量）', () => {
  const questions = generateQuestions(['+', '-', '*', '/']);
  assert.equal(questions.length, 10);
  assert.equal(questions.length, TOTAL_QUESTIONS);
  questions.forEach((q) => {
    assert.ok(Number.isInteger(q.id));
    assert.ok(typeof q.operator === 'string');
  });
});

check('仅选除法时整轮均为除法且可生成 10 题', () => {
  const questions = generateQuestions(['/']);
  assert.equal(questions.length, 10);
  assert.ok(questions.every((q) => q.operator === '/'));
});

check('仅选加法/减法/乘法时整轮均为所选运算', () => {
  for (const op of ['+', '-', '*']) {
    const questions = generateQuestions([op]);
    assert.equal(questions.length, 10);
    assert.ok(questions.every((q) => q.operator === op), `运算 ${op} 筛选失效`);
  }
});

check('多选运算时只出现所选运算', () => {
  const questions = generateQuestions(['+', '/']);
  assert.equal(questions.length, 10);
  assert.ok(questions.every((q) => q.operator === '+' || q.operator === '/'));
});

check('各运算数值范围、除法整除、减法非负（多次抽样）', () => {
  for (let run = 0; run < 100; run += 1) {
    const questions = generateQuestions(['+', '-', '*', '/']);
    questions.forEach(assertQuestionInRange);
  }
});

check('轮内同一运算下有序操作数对不重复', () => {
  for (let run = 0; run < 100; run += 1) {
    const questions = generateQuestions(['+', '-', '*', '/']);
    const keys = new Set(questions.map(pairKey));
    assert.equal(keys.size, questions.length, '出现重复的有序操作数对');
  }
});

check('题量超过候选组合数时抛出 insufficient-questions', () => {
  assert.throws(
    () => generateQuestions(['/'], 91),
    (error) => error instanceof Error && /insufficient-questions/.test(error.message)
  );
  assert.equal(canGenerate(['/'], 90), true);
  assert.equal(canGenerate(['/'], 91), false);
});

check('未选择运算时抛出 no-operators-selected', () => {
  assert.throws(
    () => generateQuestions([], 10),
    (error) => error instanceof Error && /no-operators-selected/.test(error.message)
  );
});

check('运算符别名与去重映射正确', () => {
  assert.deepEqual(normalizeOperators(['÷', '×', '−', '＋', '+']), ['/', '*', '-', '+']);
});

// ---------- 答案校验 ----------

check('空值/小数/负数/非数字被判无效', () => {
  const invalid = ['', '   ', '1.5', '-1', 'abc', '1a', '3.0', ' ', '1e3', 'NaN', null, undefined, 3, 0];
  for (const raw of invalid) {
    assert.equal(validateAnswer(raw), false, `应判为无效：${JSON.stringify(raw)}`);
  }
});

check('0 与非负整数被判有效', () => {
  const valid = ['0', '1', '23', '999999'];
  for (const raw of valid) {
    assert.equal(validateAnswer(raw), true, `应判为有效：${JSON.stringify(raw)}`);
  }
});

check('提交空值不计题且不锁定', () => {
  const state = createRoundState();
  state.startRound(SAMPLE_QUESTIONS);
  const result = state.submit('');
  assert.equal(result.status, 'invalid');
  assert.equal(state.answeredCount, 0);
  assert.equal(state.correctCount, 0);
  assert.equal(state.currentIndex, 0);
  assert.equal(state.canSubmit, true);
  assert.equal(state.enableNext, false);
});

check('输入 0 可正常判题并计分', () => {
  const state = createRoundState();
  state.startRound(makeQuestions([
    ['/', 0, 5, 0],
    ['-', 0, 0, 0],
    ['+', 1, 1, 2],
    ['*', 2, 3, 6],
    ['+', 2, 2, 4],
    ['-', 5, 1, 4],
    ['*', 1, 1, 1],
    ['/', 9, 3, 3],
    ['+', 7, 8, 15],
    ['-', 10, 10, 0],
  ]));
  const result = state.submit('0');
  assert.equal(result.status, 'correct');
  assert.equal(state.answeredCount, 1);
  assert.equal(state.correctCount, 1);
  assert.equal(state.feedback, '答对啦');
});

check('答错时记录错题并给出正确答案', () => {
  const state = createRoundState();
  state.startRound(SAMPLE_QUESTIONS);
  const result = state.submit('99');
  assert.equal(result.status, 'wrong');
  assert.ok(/正确答案是 7/.test(state.feedback));
  assert.equal(state.wrongItems.length, 1);
  assert.equal(state.wrongItems[0].expectedAnswer, 7);
  assert.equal(state.wrongItems[0].givenAnswer, 99);
  assert.equal(state.answeredCount, 1);
  assert.equal(state.correctCount, 0);
});

check('首次有效提交后锁定输入与提交，重复提交只计一次', () => {
  const state = createRoundState();
  state.startRound(SAMPLE_QUESTIONS);
  const first = state.submit('7');
  assert.equal(first.status, 'correct');
  assert.equal(state.canSubmit, false);
  assert.equal(state.enableNext, true);
  const second = state.submit('7');
  assert.equal(second.status, 'locked');
  assert.equal(state.answeredCount, 1);
  assert.equal(state.correctCount, 1);
  assert.equal(state.wrongItems.length, 0);
});

// ---------- 完整一轮流程 ----------

check('第 10 题后结果与错题明细一致', () => {
  const state = createRoundState();
  state.startRound(SAMPLE_QUESTIONS);
  const answers = ['7', '4', '12', '5', '30', '0', '0', '0', '2', '0']; // 第 4 题答错
  answers.forEach((raw, i) => {
    const result = state.submit(raw);
    assert.ok(result.status === 'correct' || result.status === 'wrong');
    if (i < answers.length - 1) {
      assert.equal(state.roundComplete, false);
      assert.equal(state.next(), true);
    }
  });
  assert.equal(state.roundComplete, true);
  assert.equal(state.view, 'result');
  assert.equal(state.answeredCount, 10);
  assert.equal(state.correctCount, 9);
  assert.equal(state.wrongItems.length, 1);
  assert.equal(state.wrongItems.length, 10 - state.correctCount);
  assert.equal(state.wrongItems[0].id, 4);
  assert.equal(state.wrongItems[0].expectedAnswer, 4);
  assert.equal(state.wrongItems[0].givenAnswer, 5);
});

check('未提交时不能进入下一题', () => {
  const state = createRoundState();
  state.startRound(SAMPLE_QUESTIONS);
  assert.equal(state.enableNext, false);
  assert.equal(state.next(), false);
  assert.equal(state.currentIndex, 0);
});

check('再练一轮后回到设置并清空本轮成绩', () => {
  const state = createRoundState();
  state.startRound(SAMPLE_QUESTIONS);
  ['7', '4', '12', '5', '30', '0', '0', '0', '2', '0'].forEach((raw, i, arr) => {
    state.submit(raw);
    if (i < arr.length - 1) state.next();
  });
  assert.equal(state.roundComplete, true);

  state.startNewRound();
  assert.equal(state.view, 'setup');
  assert.equal(state.roundComplete, false);
  assert.equal(state.correctCount, 0);
  assert.equal(state.answeredCount, 0);
  assert.equal(state.currentIndex, 0);
  assert.equal(state.wrongItems.length, 0);
  assert.equal(state.feedback, '');
  assert.equal(state.currentQuestion, null);
});

check('重开后开始新一轮计数归零', () => {
  const state = createRoundState();
  state.startRound(SAMPLE_QUESTIONS);
  state.submit('7');
  state.next();
  state.submit('4');
  state.startNewRound();
  state.startRound(SAMPLE_QUESTIONS);
  assert.equal(state.currentIndex, 0);
  assert.equal(state.correctCount, 0);
  assert.equal(state.answeredCount, 0);
  assert.equal(state.wrongItems.length, 0);
  assert.equal(state.canSubmit, true);
});

// ---------- 汇总 ----------

const total = passed + failures.length;
console.log(`\n共 ${total} 项，通过 ${passed} 项，失败 ${failures.length} 项。`);

if (failures.length > 0) {
  for (const { name, error } of failures) {
    console.error(`\n[${name}]`);
    console.error(error && error.stack ? error.stack : error);
  }
  process.exitCode = 1;
}
