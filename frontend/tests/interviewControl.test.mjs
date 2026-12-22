// G2 现场控制事件：按钮不是回答。覆盖有效答投影与面试间“当前状态”的取值口径。
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  clipsForAnswer,
  currentQuestion,
  groupInterviewTurns,
  latestStageAnswer,
  reviewPlayback,
  stageTurns,
} from '../src/product/reviewTurns.ts';

const sid = 's'.repeat(32);
const OPENING = '在订单台里，你做过哪项重要取舍？';
const PIVOT = '回到当时做项目的过程。你否掉过什么方案？';
const REPHRASED = '订单台上线前，你放弃过哪个做法？';
const CONTROL = { control: true, answer: '' };

function turn(id, extras = {}) {
  return { turn_id: id, session_id: sid, stage_id: 'resume', probe_id: 'stage-resume', question: OPENING, answer: '', ...extras };
}
const clarify = () =>
  turn('c1', {
    ...CONTROL, next_action: 'control', control_label: '指哪个项目？', question_id: 'opening:resume',
    followup_question: '我指的是「订单台」里你负责的部分：我负责订单提交页面。',
  });
const waited = () =>
  turn('c2', { ...CONTROL, next_action: 'wait', control_label: '让我想一下', question_id: 'opening:resume', followup_question: '你慢慢想。' });
const pivot = () =>
  turn('c3', { ...CONTROL, next_action: 'clarify', control_label: '换个方向', question_id: 'c3',
    followup_question: PIVOT, decision: { intent: 'pivot', topic: 'decision' } });
const rephrased = () =>
  turn('c4', { ...CONTROL, next_action: 'clarify', control_label: '请换个说法', question_id: 'opening:resume',
    followup_question: REPHRASED, decision: { intent: 'rephrase' } });
const answer = () =>
  turn('a1', { question: PIVOT, answer: '我否掉了同步改库。', followup_question: '为什么？', next_action: 'clarify',
    decision: { intent: 'ask' }, client_submission_id: 'f'.repeat(32) });

test('control events never count as answers in review, playback or recordings', () => {
  const rows = [clarify(), waited(), pivot(), answer()];
  assert.deepEqual(groupInterviewTurns(rows).answered.map((t) => t.turn_id), ['a1']);
  assert.deepEqual(groupInterviewTurns(rows).asked, []);
  assert.deepEqual(reviewPlayback(rows).map((t) => t.turn_id), ['a1']);
  assert.equal(latestStageAnswer(rows, 'resume').turn_id, 'a1');
  const clip = { sid, submissionId: 'f'.repeat(32), url: 'blob:x', seconds: 1 };
  assert.deepEqual(clipsForAnswer([clip], rows[0]), []);
  assert.deepEqual(clipsForAnswer([clip], rows[3]), [clip]);
});

test('clarification keeps the question and its number; the reply shows until the candidate continues', () => {
  const first = stageTurns([clarify()], 'resume');
  assert.equal(first.carrier, undefined, '没有作答也没有换题：题面仍是开场题');
  assert.equal(first.answered, 0);
  assert.equal(first.control.turn_id, 'c1');
  // 作答之后回应退场；等待控制只给等待提示，题面不变
  const later = stageTurns([clarify(), answer()], 'resume');
  assert.equal(later.control, undefined);
  assert.equal(later.answered, 1);
  assert.equal(later.last.turn_id, 'a1');
  const waiting = stageTurns([clarify(), waited()], 'resume');
  assert.equal(waiting.latest.followup_question, '你慢慢想。');
  assert.equal(waiting.control, undefined);
  assert.equal(waiting.carrier, undefined);
});

test('a topic change carries the new prompt; a rewording keeps the question id', () => {
  const moved = stageTurns([clarify(), pivot()], 'resume');
  assert.equal(moved.carrier.followup_question, PIVOT);
  assert.equal(moved.carrier.question_id, 'c3', '换题才换题号');
  assert.equal(moved.control, undefined, '新题面已是题干，不重复给回应');
  assert.equal(moved.answered, 0, '换方向不是一次作答');
  assert.equal(moved.last, undefined, '控制轮不能成为更正对象');
  const worded = stageTurns([rephrased()], 'resume');
  assert.equal(worded.carrier.followup_question, REPHRASED);
  assert.equal(worded.carrier.question_id, 'opening:resume', '同一道题换个说法仍是同一题');
  assert.equal(worded.answered, 0);
  assert.equal(currentQuestion([waited(), clarify()], 'resume'), undefined, '纯控制与等待都不承载题面');
  assert.equal(currentQuestion([waited(), pivot()], 'resume').turn_id, 'c3');
});

test('a relisten replays the original question and shows no separate reply', () => {
  const again = turn('c5', {
    ...CONTROL, next_action: 'control', control_label: '请再说一遍题目', question_id: 'opening:resume',
    followup_question: OPENING, decision: { intent: 'repeat', wording_reason: 'interrupted_question' },
    voice_playbacks: [{ completed_chars: 3, end_ms: 900, outcome: 'cancelled' }], heard_chars: 3,
  });
  const view = stageTurns([again], 'resume');
  assert.equal(view.control, undefined, '回应就是原题本身，不在题干下重复一行');
  assert.equal(view.carrier, undefined);
  assert.equal(view.answered, 0);
  assert.equal(view.last, undefined);
});
