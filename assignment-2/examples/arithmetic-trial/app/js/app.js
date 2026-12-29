// 界面交互模块：只通过 createRoundState 读写答题状态，不重复实现判定逻辑。
import { createRoundState } from './round-state.js';
import { generateQuestions } from './quiz-generator.js';

const OPERATOR_SYMBOLS = { '+': '+', '-': '−', '*': '×', '/': '÷' };
const TOTAL = 10;

function byId(id) {
  return document.getElementById(id);
}

function buildQuestionText(question) {
  const symbol = OPERATOR_SYMBOLS[question.operator] || question.operator;
  return `${question.left} ${symbol} ${question.right} = ?`;
}

function init() {
  const round = createRoundState();

  const screenStart = byId('screen-start');
  const screenQuiz = byId('screen-quiz');
  const screenResult = byId('screen-result');

  const operatorFieldset = byId('operator-fieldset');
  const startMessage = byId('start-message');
  const btnStart = byId('btn-start');

  const statIndex = byId('stat-index');
  const statCorrect = byId('stat-correct');
  const statProgress = byId('stat-progress');
  const questionText = byId('question-text');
  const answerInput = byId('answer-input');
  const btnSubmit = byId('btn-submit');
  const feedback = byId('feedback');
  const btnNext = byId('btn-next');

  const resultSummary = byId('result-summary');
  const wrongList = byId('wrong-list');
  const wrongEmpty = byId('wrong-empty');
  const btnRestart = byId('btn-restart');

  const operatorInputs = Array.from(
    operatorFieldset.querySelectorAll('input[type="checkbox"][name="operator"]')
  );

  function selectedOperators() {
    return operatorInputs.filter((input) => input.checked).map((input) => input.value);
  }

  function showScreen(view) {
    screenStart.hidden = view !== 'setup';
    screenQuiz.hidden = view !== 'play';
    screenResult.hidden = view !== 'result';
  }

  function setLockedOperators(locked) {
    if (operatorFieldset) {
      operatorFieldset.disabled = locked;
    }
    operatorInputs.forEach((input) => {
      input.disabled = locked;
    });
  }

  function renderPlay() {
    const question = round.currentQuestion;
    const total = round.totalQuestions || TOTAL;
    if (!question) {
      return;
    }

    statIndex.textContent = `${round.currentIndex + 1}/${total}`;
    statCorrect.textContent = `${round.correctCount} 题`;
    statProgress.textContent = `已答 ${round.answeredCount}/${total}`;

    questionText.textContent = buildQuestionText(question);

    feedback.textContent = round.feedback;
    feedback.classList.remove('is-correct', 'is-wrong', 'is-invalid');
    if (round.feedback === '答对啦') {
      feedback.classList.add('is-correct');
    } else if (round.feedback) {
      feedback.classList.add('is-wrong');
    }

    answerInput.disabled = !round.canSubmit;
    btnSubmit.disabled = !round.canSubmit;
    btnNext.disabled = !round.enableNext;
    btnNext.hidden = !round.enableNext;
    btnNext.textContent = round.currentIndex + 1 >= total ? '查看成绩' : '下一题';
  }

  function renderResult() {
    const total = round.totalQuestions || TOTAL;
    const correctCount = round.correctCount;
    const percent = Math.round((correctCount / total) * 100) + '%';

    resultSummary.textContent = `答对 ${correctCount}/${total}，正确率 ${percent}`;

    wrongList.textContent = '';
    const wrongItems = round.wrongItems;

    wrongItems.forEach((item) => {
      const li = document.createElement('li');
      li.className = 'wrong-item';

      const symbol = OPERATOR_SYMBOLS[item.operator] || item.operator;
      const questionLine = `${item.left} ${symbol} ${item.right} = ?`;
      const given = 'givenRaw' in item && item.givenRaw !== undefined
        ? item.givenRaw
        : String(item.givenAnswer);

      const face = document.createElement('p');
      face.className = 'wrong-face';
      face.textContent = `题面：${questionLine}`;

      const yours = document.createElement('p');
      yours.className = 'wrong-yours';
      yours.textContent = `你的作答：${given === '' ? '（未作答）' : given}`;

      const right = document.createElement('p');
      right.className = 'wrong-right';
      right.textContent = `正确答案：${item.expectedAnswer}`;

      li.append(face, yours, right);
      wrongList.append(li);
    });

    wrongEmpty.hidden = wrongItems.length > 0;
  }

  function render() {
    const view = round.view;
    showScreen(view);

    if (view === 'setup') {
      setLockedOperators(false);
    } else if (view === 'play') {
      setLockedOperators(true);
      renderPlay();
    } else {
      setLockedOperators(true);
      renderResult();
    }
  }

  function handleStart() {
    const ops = selectedOperators();
    if (ops.length === 0) {
      startMessage.hidden = false;
      startMessage.textContent = '请选择至少一种运算';
      render();
      return;
    }

    startMessage.hidden = true;
    startMessage.textContent = '';

    const questions = generateQuestions(ops, TOTAL);
    round.startRound(questions);

    answerInput.value = '';
    render();
    if (!answerInput.disabled) {
      answerInput.focus();
    }
  }

  function handleSubmit() {
    if (round.view !== 'play') {
      return;
    }

    const result = round.submit(answerInput.value);

    if (result.status === 'invalid') {
      feedback.textContent = round.feedback;
      feedback.classList.remove('is-correct', 'is-wrong');
      feedback.classList.add('is-invalid');
      answerInput.focus();
      return;
    }

    if (result.status === 'ignored') {
      return;
    }

    renderPlay();
    if (round.view === 'result') {
      screenStart.hidden = true;
      screenQuiz.hidden = false;
      screenResult.hidden = true;
      answerInput.disabled = true;
      btnSubmit.disabled = true;
      btnNext.disabled = false;
      btnNext.hidden = false;
      btnNext.textContent = '查看成绩';
    }
    if (round.enableNext) {
      btnNext.focus();
    }
  }

  function handleNext() {
    if (round.view === 'result') {
      render();
      return;
    }
    if (round.view !== 'play' || !round.enableNext) {
      return;
    }
    round.next();
    if (round.view === 'play') {
      answerInput.value = '';
      render();
      if (!answerInput.disabled) {
        answerInput.focus();
      }
    } else {
      render();
    }
  }

  function handleRestart() {
    round.startNewRound();
    startMessage.hidden = true;
    startMessage.textContent = '';
    answerInput.value = '';
    feedback.textContent = '';
    feedback.classList.remove('is-correct', 'is-wrong', 'is-invalid');
    render();
    btnStart.focus();
  }

  btnStart.addEventListener('click', handleStart);
  btnSubmit.addEventListener('click', handleSubmit);
  btnNext.addEventListener('click', handleNext);
  btnRestart.addEventListener('click', handleRestart);

  answerInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      handleSubmit();
    }
  });

  operatorInputs.forEach((input) => {
    input.addEventListener('change', () => {
      if (selectedOperators().length > 0 && !startMessage.hidden) {
        startMessage.hidden = true;
        startMessage.textContent = '';
      }
    });
  });

  render();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}
