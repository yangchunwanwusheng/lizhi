import assert from 'node:assert/strict';
import test from 'node:test';
import { VoiceTurn, submissionDelay } from '../src/product/voiceTurn.ts';

test('a short partial may become an acknowledgement or a new answer', () => {
  for (const [partial, final, takesOver] of [
    ['我', '我在听', false],
    ['嗯', '嗯，您继续说', false],
    ['可以', '可以的', false],
    ['嗯', '嗯，但我还没说完', true],
    ['哦', '哦，那我要改一下', true],
    ['对', '对，这里有两个原因', true],
    ['我', '我不同意', true],
  ]) {
    const turn = new VoiceTurn();
    const send = (type, text) => turn.receive({ type, id: 'i', text }, true, false);
    assert.equal(send('partial', partial).interrupt, false);
    assert.equal(send('partial', final).interrupt, takesOver, final);
    assert.deepEqual(send('final', final).committed, takesOver ? [final] : []);
    assert.equal(send('partial', partial), undefined);
  }
});

test('an acknowledgement spanning the last playback frame is not a new answer', () => {
  const turn = new VoiceTurn();
  turn.receive({ type: 'start', id: 'a' }, true, false);
  const ack = { type: 'final', id: 'a', text: '对' };
  assert.deepEqual(turn.receive(ack, false, false).committed, []);
  assert.deepEqual(turn.receive({ ...ack, id: 'b' }, false, false).committed, ['对']);
});

test('late callbacks cannot reopen a finalized or discarded segment', () => {
  const turn = new VoiceTurn();
  const send = (id, type, text, begin) => turn.receive({ id, type, text, begin }, false, false);
  send('s2', 'partial', '后', 500);
  send('s1', 'partial', '前', 100);
  assert.equal(send('s2', 'final', '后半句', 500).partial, '前后半句');
  assert.equal(send('s2', 'partial', '覆盖', 500), undefined);
  assert.deepEqual(send('s1', 'final', '前半句', 100).committed, ['前半句', '后半句']);
  assert.equal(send('late', 'final', '较早片段', 250), undefined);
  turn.frame(32000);
  send('s3', 'start', '');
  turn.discard();
  assert.equal(send('s3', 'final', '上一题'), undefined);
  assert.equal(send('new-id', 'final', '上一题', 950), undefined);
  assert.deepEqual(send('s4', 'final', '下一题', 1010).committed, ['下一题']);
});

test('long pauses, an approaching next phrase and continuous sound delay automatic submission', () => {
  const delay = (text, now, signal = 0, voice = 0) => submissionDelay(text, 0, now, signal, voice);
  assert.equal(delay('第一……', 3500), null);
  assert.equal(delay('我想一下', 3600), null);
  assert.equal(delay('我主要做了两件事，', 1800), 500);
  assert.equal(delay('下一步是回滚', 1800), 500);
  assert.equal(delay('我说完了。', 1250), 0);
  assert.equal(delay('我说完了。', 1250, 1200), 190);
  assert.equal(delay('我说完了。', 1440, 1400, 1400), 1060);
  assert.equal(delay('我说完了。', 4000, 3980, 3980), null);
});

test('a final may count silence already heard while the transcript was in flight', () => {
  const at = (time, signal = 1280, voice = 1200, text = '我会先去主库查订单。') =>
    submissionDelay(text, 2000, time, signal, voice);
  assert.equal(at(2000), 530);
  assert.equal(at(2530), 0);
  assert.equal(at(2530, 2480, 2480), 1050, 'continued speech still delays the answer');
  assert.ok(at(2530, 2480, 1200) > 0, 'a newly starting syllable keeps the floor');
  assert.equal(at(2000, 0, 0), 1250, 'a missing microphone clock is not evidence of silence');
  assert.equal(at(2000, 1280, 0), 1250, 'a lone noise spike is insufficient');
  assert.equal(at(2000, 1280, 1200, '这是因为'), null);
  assert.equal(at(2000, 1280, 1200, '先去主库查'), 2300);
  assert.equal(at(2000, 1280, 1200, '我先讲一下背景。'), 2800);
  assert.equal(submissionDelay('我现在去了。', 2000, 2000, 1280, 1200, true), 2800);
  assert.equal(submissionDelay('说完了。', 3000, 3000, 1300, 1300), 250);
  assert.equal(submissionDelay('说完了。', 9000, 9000, 1300, 1300), 1250);
});

test('a full stop supplied by ASR does not turn a spoken outline into an answer', () => {
  for (const text of [
    '我分两点说。',
    '我分两点说，第一。',
    '接下来分三个方面讲。',
    '先用租户和请求号去重，我补充一下。',
    '我再解释一下。',
  ]) {
    assert.equal(submissionDelay(text, 0, 3500, 0, 0), null, text);
  }
  for (const text of ['我先说一下我的分工。', '嗯，我先介绍一下项目背景。']) {
    assert.ok(submissionDelay(text, 0, 1600, 0, 0) > 0, text);
    assert.equal(submissionDelay(text, 0, 3100, 0, 0), 0, text);
  }
  for (const text of [
    '我负责数据库。',
    '我分两点说。第一，任务必须能重试。',
    '我补充一下，重试时要校验内容。',
    '您能再说一下吗？',
    '我选第一。',
  ]) {
    assert.equal(submissionDelay(text, 0, 1250, 0, 0), 0, text);
  }
});

test('revising a very short fragment buys time without replacing it or holding a full answer', () => {
  for (const [partial, final, revised] of [
    ['我想', '我现在去了。', true],
    ['先得', '稍等会儿。', true],
    ['我想', '我想试试。', false],
    ['同意', '同意。', false],
    ['你能再说一遍吗', '您能再说一遍吗？', false],
    ['我想', '我先查一下数据库里的订单。', false],
  ]) {
    const turn = new VoiceTurn();
    turn.receive({ id: 'a', type: 'partial', text: partial }, false, false);
    const result = turn.receive({ id: 'a', type: 'final', text: final }, false, false);
    assert.deepEqual(result.committed, [final]);
    assert.equal(turn.revisedShort, revised, final);
    assert.equal(submissionDelay(final, 0, 2150, 0, 0, turn.revisedShort) > 0, revised);
    assert.equal(submissionDelay(final, 0, 3000, 0, 0, turn.revisedShort), 0);
    turn.receive({ id: 'b', type: 'final', text: '查完了。' }, false, false);
    assert.equal(turn.revisedShort, false, 'the earlier hypothesis belongs only to its segment');
  }
});
