// 答题状态模块：维护题目、作答、判分与轮次结果
// 契约：createRoundState() 返回状态机，不直接操作 DOM。
// 只读 getters：view、canSubmit、enableNext、roundComplete、
// currentIndex、correctCount、wrongItems、feedback。

export const TOTAL_QUESTIONS = 10;

const NON_NEGATIVE_INTEGER = /^(?:0|[1-9][0-9]*)$/;

// 公开的答案校验：仅接受 0 和非负整数字符串。
export function validateAnswer(raw) {
  if (typeof raw !== 'string') {
    return false;
  }
  return NON_NEGATIVE_INTEGER.test(raw);
}

export function createRoundState() {
  let view = 'setup';
  let questions = [];
  let index = 0;
  let correctCount = 0;
  let answeredCount = 0;
  let locked = false;
  let roundComplete = false;
  let feedback = '';
  const wrongItems = [];

  function currentQuestion() {
    return questions[index] || null;
  }

  // 开始新一轮：传入题目数组（问答对象需含 id、operator、left、right、answer）。
  function startRound(nextQuestions) {
    if (!Array.isArray(nextQuestions) || nextQuestions.length === 0) {
      throw new RangeError('invalid-questions: 需要非空的题目数组');
    }
    questions = nextQuestions.map((q) => ({ ...q }));
    index = 0;
    correctCount = 0;
    answeredCount = 0;
    locked = false;
    roundComplete = false;
    feedback = '';
    wrongItems.length = 0;
    view = 'play';
    return currentQuestion();
  }

  function startNewRound() {
    questions = [];
    index = 0;
    correctCount = 0;
    answeredCount = 0;
    locked = false;
    roundComplete = false;
    feedback = '';
    wrongItems.length = 0;
    view = 'setup';
    return getView();
  }

  // 提交答案：无效输入不推进题号、不计分；首次有效提交后本题锁定。
  function submit(raw) {
    if (view !== 'play' || roundComplete) {
      return { status: 'ignored', feedback };
    }
    const question = currentQuestion();
    if (!question) {
      return { status: 'ignored', feedback };
    }
    if (locked) {
      return { status: 'locked', feedback, correct: lastCorrect };
    }
    if (!validateAnswer(raw)) {
      feedback = '请输入 0 或正整数作为答案。';
      return { status: 'invalid', feedback };
    }

    const expected = question.answer;
    const answered = Number(raw);
    const isCorrect = answered === expected;
    lastCorrect = isCorrect;
    locked = true;
    answeredCount += 1;

    if (isCorrect) {
      correctCount += 1;
      feedback = '答对啦';
    } else {
      wrongItems.push({
        id: question.id,
        operator: question.operator,
        left: question.left,
        right: question.right,
        expectedAnswer: expected,
        givenAnswer: answered,
        givenRaw: raw,
      });
      feedback = `答错了，正确答案是 ${expected}。`;
    }

    if (answeredCount >= questions.length) {
      roundComplete = true;
      view = 'result';
    }

    return { status: isCorrect ? 'correct' : 'wrong', feedback, correct: isCorrect };
  }

  let lastCorrect = null;

  // 进入下一题：仅在本题已有效提交且未结束时有效。
  function next() {
    if (!locked || roundComplete) {
      return false;
    }
    index += 1;
    locked = false;
    lastCorrect = null;
    feedback = '';
    return true;
  }

  function getView() {
    return view;
  }

  return {
    startRound,
    startNewRound,
    submit,
    next,
    get view() {
      return getView();
    },
    get canSubmit() {
      return view === 'play' && !locked && !roundComplete;
    },
    get enableNext() {
      return view === 'play' && locked && !roundComplete;
    },
    get roundComplete() {
      return roundComplete;
    },
    get currentIndex() {
      return index;
    },
    get totalQuestions() {
      return questions.length || TOTAL_QUESTIONS;
    },
    get correctCount() {
      return correctCount;
    },
    get answeredCount() {
      return answeredCount;
    },
    get wrongItems() {
      return wrongItems.map((item) => Object.freeze({ ...item }));
    },
    get currentQuestion() {
      const q = currentQuestion();
      return q ? Object.freeze({ ...q }) : null;
    },
    get feedback() {
      return feedback;
    },
  };
}

export default createRoundState;
