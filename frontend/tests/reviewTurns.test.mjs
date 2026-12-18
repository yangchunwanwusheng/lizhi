import test from 'node:test';
import assert from 'node:assert/strict';
import { groupInterviewTurns, confirmationLines, replyLabel } from '../src/product/reviewTurns.ts';

function row(turn_id, extras = {}) {
  return {
    turn_id,
    stage_id: 'questions',
    question: '还有什么想问的？',
    answer: '想问' + turn_id,
    decision: { intent: 'ask_employer' },
    reply_source: 'unknown',
    ...extras,
  };
}

test('questions, corrections, pauses and answers have separate totals without reordering the transcript', () => {
  const rows = [
    row('1', { stage_id: 'intro', decision: { intent: 'ask' } }),
    row('2', { decision: { intent: 'rephrase' }, stage_id: 'design' }),
    row('3', { next_action: 'wait' }),
    row('4', { followup_topic: 'mentoring' }),
    row('5', { followup_topic: 'hiring', correction_of: '4' }),
    row('6', { reply_source: 'posting' }),
    row('7', { reply_source: 'hypothetical' }),
    row('8', { retracted: true }),
    row('9', { decision: { intent: 'no_questions' } }),
    row('10', { decision: { intent: 'withdraw' } }),
    row('11', { followup_topic: 'hiring', next_action: 'finish' }),
  ];
  const { answered, asked, pending } = groupInterviewTurns(rows);
  assert.deepEqual(
    answered.map((t) => t.turn_id),
    ['1'],
  );
  assert.deepEqual(
    asked.map((t) => t.turn_id),
    ['5', '6', '7', '11'],
  );
  assert.equal(pending.length, 1);
  assert.equal(pending[0].title, '招聘流程');
  assert.deepEqual(
    pending[0].items.map((t) => t.turn_id),
    ['5', '11'],
  );
  const text = confirmationLines(pending).join('\n');
  assert.match(text, /待向招聘方确认/);
  assert.match(text, /- \[ \] 想问5/);
  assert.match(text, /- \[ \] 想问11/);
  assert.doesNotMatch(text, /想问[346789]/);
  assert.equal(replyLabel(rows[5]), '岗位原文');
  assert.equal(replyLabel(rows[6]), '模拟举例');
  assert.equal(replyLabel(rows[7]), '待确认');
  assert.equal(rows.length, 11);
});

test('older questions without a topic retain the original text, local sessions do not certify employer facts', () => {
  const { answered, asked, pending } = groupInterviewTurns([
    row('A', { followup_topic: '__proto__', answer: '谁负责代码评审？' }),
    row('B', { engine: 'local', decision: undefined, reply_source: undefined, answer: '希望了解新人带教。' }),
    row('C', { reply_source: 'posting' }),
  ]);
  assert.equal(answered.length, 0);
  assert.equal(asked.length, 3);
  const text = confirmationLines(pending).join('\n');
  assert.match(text, /谁负责代码评审/);
  assert.match(text, /希望了解新人带教/);
  assert.equal(confirmationLines([]).length, 0);
});
