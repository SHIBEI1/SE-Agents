// 题目生成模块：按所选运算生成整轮练习题
// 契约：generateQuestions(operators, count = 10) -> [{ id, operator, left, right, answer }]
// 运算符号：'+'、'-'、'*'、'/'（界面上的 ÷ 会由调用方映射为 '/'，此处也兼容 '÷'）

const SUPPORTED_OPERATORS = ['+', '-', '*', '/'];
const OPERATOR_ALIASES = { '÷': '/', '×': '*', '−': '-', '＋': '+' };

export const DEFAULT_QUESTION_COUNT = 10;
export const MAX_ATTEMPTS_PER_OPERATOR = 2000;

function normalizeOperator(raw) {
  if (typeof raw !== 'string') {
    return null;
  }
  const value = raw.trim();
  const normalized = OPERATOR_ALIASES[value] || value;
  return SUPPORTED_OPERATORS.includes(normalized) ? normalized : null;
}

export function normalizeOperators(operators) {
  const list = Array.isArray(operators) ? operators : [operators];
  const result = [];
  for (const raw of list) {
    const normalized = normalizeOperator(raw);
    if (normalized && !result.includes(normalized)) {
      result.push(normalized);
    }
  }
  return result;
}

// 返回该运算在规则范围内的全部候选“有序操作数对”数量。
function candidatePairCount(operator) {
  switch (operator) {
    case '+':
      return 21 * 21; // 0..20 × 0..20
    case '-':
      // 被减数 0..20，减数 0..被减数
      return (21 * 22) / 2;
    case '*':
      return 10 * 10; // 0..9 × 0..9
    case '/':
      return 9 * 10; // 除数 1..9，商 0..9
    default:
      return 0;
  }
}

// 调用方在开始练习前可用此函数做可行性校验，避免生成阶段才发现不足。
export function canGenerate(operators, count = DEFAULT_QUESTION_COUNT) {
  const ops = normalizeOperators(operators);
  if (ops.length === 0) {
    return false;
  }
  if (!Number.isInteger(count) || count <= 0) {
    return false;
  }
  let total = 0;
  for (const op of ops) {
    total += candidatePairCount(op);
  }
  return total >= count;
}

function randomInt(min, max) {
  return min + Math.floor(Math.random() * (max - min + 1));
}

// 生成一对符合规则的操作数，返回 { left, right, answer }。
function randomPair(operator) {
  switch (operator) {
    case '+': {
      const left = randomInt(0, 20);
      const right = randomInt(0, 20);
      return { left, right, answer: left + right };
    }
    case '-': {
      const left = randomInt(0, 20);
      const right = randomInt(0, left); // 保证结果非负
      return { left, right, answer: left - right };
    }
    case '*': {
      const left = randomInt(0, 9);
      const right = randomInt(0, 9);
      return { left, right, answer: left * right };
    }
    case '/': {
      const divisor = randomInt(1, 9); // 除数从不为 0
      const quotient = randomInt(0, 9);
      const dividend = divisor * quotient;
      return { left: dividend, right: divisor, answer: quotient };
    }
    default:
      throw new RangeError(`unsupported-operator: ${operator}`);
  }
}

function pairKey(operator, left, right) {
  return `${operator}|${left}|${right}`;
}

export function generateQuestions(operators, count = DEFAULT_QUESTION_COUNT) {
  const ops = normalizeOperators(operators);

  if (ops.length === 0) {
    throw new RangeError('no-operators-selected: 请选择至少一种运算');
  }
  if (!Number.isInteger(count) || count <= 0) {
    throw new RangeError('invalid-count: 题量必须为正整数');
  }

  const totalCandidates = ops.reduce((sum, op) => sum + candidatePairCount(op), 0);
  if (totalCandidates < count) {
    throw new RangeError(
      `insufficient-questions: 所选运算共有 ${totalCandidates} 种可出题组合，少于所需的 ${count} 题`
    );
  }

  const used = new Set();
  const questions = [];
  const attempts = new Map(ops.map((op) => [op, 0]));

  let nextId = 1;

  while (questions.length < count) {
    let created = false;

    // 依次轮转各运算，保证所选运算尽量均匀出现。
    for (let i = 0; i < ops.length && questions.length < count; i += 1) {
      const operator = ops[i];
      const tries = attempts.get(operator) + 1;
      attempts.set(operator, tries);

      if (tries > MAX_ATTEMPTS_PER_OPERATOR) {
        throw new RangeError(
          `insufficient-questions: 运算 ${operator} 累计尝试 ${MAX_ATTEMPTS_PER_OPERATOR} 次后仍未能凑足 ${count} 道题`
        );
      }

      const { left, right, answer } = randomPair(operator);
      const key = pairKey(operator, left, right);
      if (used.has(key)) {
        continue;
      }

      used.add(key);
      questions.push({
        id: nextId,
        operator,
        left,
        right,
        answer,
      });
      nextId += 1;
      created = true;
    }

    if (!created) {
      // 全部运算本轮都撞到重复，继续下一轮重试；上限由 attempts 控制。
      const exceeded = ops.some((op) => attempts.get(op) > MAX_ATTEMPTS_PER_OPERATOR);
      if (exceeded) {
        throw new RangeError(
          `insufficient-questions: 累计尝试 ${MAX_ATTEMPTS_PER_OPERATOR} 次后仍未能生成 ${count} 道不重复题目`
        );
      }
    }
  }

  return questions;
}

export default generateQuestions;
