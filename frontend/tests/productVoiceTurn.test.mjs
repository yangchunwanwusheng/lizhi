import assert from 'node:assert/strict';
import test from 'node:test';
import { VoiceTurn, lastWordAt, preparationDelay, resumedSpeech, submissionDelay, submissionPlan } from '../src/product/voiceTurn.ts';

test('long pauses defer submission and any preparation, explicit replies stay responsive', () => {
  const plan = (now, text = '这次只看了其中一张。', request = false) =>
    submissionPlan(text, 1000, now, 200, 200, false, request, true);
  assert.equal(plan(1000).delay, 4000);
  assert.equal(plan(4600).delay, 400);
  assert.equal(plan(5000).delay, 0);
  assert.equal(plan(5000, '我想一下。').delay, null);
  assert.equal(plan(4500, '先说一下情况。').delay, 500);
  assert.equal(plan(1000, '请您再说一次？', true).delay, 600);
  assert.equal(preparationDelay(1000, 200, 4000), 3000);
});

test('only established silence can advance preparation, never the answer clock', () => {
  assert.equal(preparationDelay(1000, 0), 120);
  assert.equal(preparationDelay(1000, 1002), 120);
  assert.equal(preparationDelay(1000, 960), 120);
  assert.equal(preparationDelay(1000, 860), 60);
  assert.equal(preparationDelay(1000, 800), 0);
  assert.equal(preparationDelay(1000, 200), 0);
  // 未达到整帧活动门限的轻声续说，最新本地样本仍能挡住预备与交卷。
  assert.equal(resumedSpeech(new Float32Array(512).fill(0.012), 0.002), true);
  const plan = submissionPlan('我先查的原始记录。', 1000, 1000, 200, 200);
  assert.equal(plan.preparable, true);
  assert.ok(plan.delay >= 300);
});

test('preparation uses the existing automatic handoff and excludes incomplete openings', () => {
  for (const [text, eligible] of [
    ['我负责数据库。', true],
    ['我分两点说。', false],
    ['我先说一下我的分工。', false],
    ['我还没说完……', false],
    ['我负责数据库', false],
    ['我觉得。', false],
  ]) {
    const args = [text, 1000, 1000, 0, 0];
    const plan = submissionPlan(...args);
    assert.equal(plan.delay, submissionDelay(...args), text);
    assert.equal(plan.preparable, eligible, text);
  }
  assert.equal(submissionPlan('我先查数据库。', 1000, 1000, 0, 0, true).preparable, false);
});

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
  assert.equal(delay('我说完了。', 4000, 3980, 3980), 1080);
  // 只有声音没有字，再宽限五秒也照样交。
  assert.equal(delay('我说完了。', 7500, 7480, 7480), 700);
  assert.equal(delay('我说完了。', 8200, 8180, 8180), 0);
});

test('a final may count silence already heard while the transcript was in flight', () => {
  const at = (time, signal = 1280, voice = 1200, text = '我会先去主库查订单。') =>
    submissionDelay(text, 2000, time, signal, voice);
  assert.equal(at(2000), 600);
  assert.equal(at(2600), 0);
  assert.equal(at(2530, 2480, 2480), 1050, 'continued speech still delays the answer');
  assert.ok(at(2530, 2480, 1200) > 0, 'a newly starting syllable keeps the floor');
  assert.equal(at(2000, 0, 0), 1250, 'a missing microphone clock is not evidence of silence');
  assert.equal(at(2000, 1280, 0), 1250, 'a lone noise spike is insufficient');
  assert.equal(at(2000, 1280, 1200, '这是因为'), null);
  assert.equal(at(2000, 1280, 1200, '先去主库查'), 2300);
  assert.equal(at(2000, 1280, 1200, '我先讲一下背景。'), 2800);
  assert.equal(submissionDelay('我现在去了。', 2000, 2000, 1280, 1200, true), 2800);
  assert.equal(submissionDelay('说完了。', 3000, 3000, 1300, 1300), 600);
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

test('听到题目只应了一声“um”，不当成回答交上去；答“好的”“OK”照常交', () => {
  for (const text of ['Um.', 'Uh, hmm.', 'Well,', 'So.', '呃。', '嗯，呃。']) assert.equal(submissionDelay(text, 0, 6000, 0, 0), null, text);
  for (const text of ['好的。', 'OK.', 'Yeah.', '啊？', '我不知道。', 'So we retry.']) assert.notEqual(submissionDelay(text, 0, 6000, 0, 0), null, text);
});

test('revising a very short fragment buys time without replacing it or holding a full answer', () => {
  for (const [partial, final, revised] of [
    ['我想', '我现在去了。', true],
    ['等问理一下思路', '帮我理一下思路。', true],
    ['我先想一下原因', '我先查一下原因。', true],
    ['我对比了两份收据', '我对比了两份数据。', false],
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

test('an unfinished outline or rephrasing still owns the floor after ASR inserts a period', () => {
  for (const text of [
    '我换个说法。',
    '我再换一种说法。',
    '让我先理一下思路。',
    '等我理一下思路。',
    '我的理解是这样的。',
    '原因主要有两个。',
    '这件事情有三个原因。',
    '我分以下几个步骤。',
  ]) {
    const delay = submissionDelay(text, 1700, 3600, 900, 900);
    assert.ok(delay === null || delay > 0, text);
  }
  for (const complete of [
    '我换个说法，只有提交成功后才能投递。',
    '原因有两个，超时和并发冲突。',
    '排查了两个原因。',
    '请求的状态是这样的，不能直接重发。',
    '证据一共有两条吗？',
  ]) {
    assert.equal(submissionDelay(complete, 1700, 2300, 900, 900), 0, complete);
  }
});

test('only a stable explicit handoff can use the shorter end of the existing silence window', () => {
  const question = '能请您再解释一下这个约束吗？';
  const state = new VoiceTurn();
  state.receive({ type: 'partial', id: 'a', text: question.slice(0, -1) }, true, false);
  assert.equal(state.waiting, true);
  state.receive({ type: 'final', id: 'a', text: question }, false, false);
  assert.equal(state.replyRequested, true);
  const delay = (now, signal, voice) =>
    submissionDelay(question, 1800, now, signal, voice, false, state.replyRequested);
  assert.equal(delay(1800, 1000, 1000), 600);
  assert.equal(delay(2400, 1000, 1000), 0);
  assert.ok(delay(2100, 2020, 1000) > 0, 'even one new syllable postpones the decision');
  assert.ok(delay(2100, 2020, 2020) >= 1020, 'continuing speech keeps the usual voice floor');
  assert.equal(delay(1800, 500, 500), 600, 'leave at least 600ms after the final');
  assert.equal(delay(1800, 0, 0), 1250, 'no microphone evidence');
  for (const [id, interim, final] of [
    ['b', '之前是怎么确定的', question],
    ['c', '', question],
    ['d', '我先查库，再核对状态', '我先查库，再核对状态。'],
    ['e', '我说完了以后', '我说完了。'],
  ]) {
    if (interim) state.receive({ type: 'partial', id, text: interim }, false, false);
    state.receive({ type: 'final', id, text: final }, false, false);
    assert.equal(state.replyRequested, false, id);
  }
  state.receive({ type: 'partial', id: 'f', text: '我的回答到此结束' }, false, false);
  state.receive({ type: 'final', id: 'f', text: '我的回答到此结束。' }, false, false);
  assert.equal(state.replyRequested, true);
  state.discard();
  assert.equal(state.replyRequested, false);
});

test('an onset between completed packets can postpone submission without mistaking steady noise for speech', () => {
  const tail = new Float32Array(512);
  assert.equal(resumedSpeech(tail, 0), false);
  tail.fill(0.014);
  assert.equal(resumedSpeech(tail, 0.012), false);
  tail.fill(0);
  tail.fill(0.025, 380);
  assert.equal(resumedSpeech(tail, 0.002), true);
});

test('卡壳的话不当成答完交上去，句子里带同样的词照常提交', () => {
  const delay = (text) => submissionDelay(text, 1000, 1000, 0, 0);
  for (const text of [
    '我先讲一下架构，等等。', '这个方案我再想想。', '先说第一步，再想一下。', '嗯，等会。', '等等，我还没想好。', '等会儿再说。',
    '我先讲一下架构，等一下。', '这个方案我想想。', '等会儿。', '等等',
  ]) assert.equal(delay(text), null, text);
  for (const text of [
    '我们等会儿会重试。', '再想想它的缺点，主要有两个。', '等一下游服务返回再写库。', '日志里记了请求号、耗时等等。', '超时以后让请求等会儿。',
  ]) assert.notEqual(delay(text), null, text);
});

test('听写终稿来得晚，也至少留600毫秒看一眼', () => {
  // 麦克风已经静了一秒，终稿才到。
  assert.equal(submissionDelay('我先查的原始记录。', 2000, 2000, 1000, 1000), 600);
  assert.equal(submissionDelay('请问可以再讲一下吗？', 2000, 2000, 1000, 1000, false, true), 600);
  assert.equal(submissionDelay('我先查的原始记录。', 2000, 2000, 1900, 1900), 1150);
});

test('另外要求多静一会儿时从末音算起，不影响已经静够的', () => {
  const at = (now, hold) => submissionPlan('我会先去主库查订单。', 2000, now, 1280, 1200, false, false, false, hold).delay;
  assert.equal(at(2000, 0), 600);
  assert.equal(at(2000, 3200), 2400);
  assert.equal(at(4400, 3200), 0);
  // 没测到音量时从终稿算起。
  assert.equal(submissionPlan('我会先去主库查订单。', 2000, 2000, 0, 0, false, false, false, 3200).delay, 3200);
});

test('听写给了句末时刻，终稿来得再晚、说得再轻都按它算', () => {
  const at = (started, voice, hold, ended) =>
    submissionPlan('我会先去主库查订单。', started, started, voice, voice, false, false, false, hold, ended).delay;
  assert.equal(at(7000, 1500, 0, 1500), 600, '五秒多以后才到的终稿');
  assert.equal(at(7000, 1500, 3200, 1500), 600);
  assert.equal(at(2000, 0, 3200, 1200), 2400, '一直没测到音量');
  // 句末之后又有动静，仍从最后的动静算起。
  assert.equal(at(2000, 1800, 3200, 1200), 3000);
  assert.equal(lastWordAt(7000, 1500), 7000, '没给时刻，也不拿太早的声音当末音');
});

test('几句一起定稿时，结束时刻跟着最后一句', () => {
  const turn = new VoiceTurn();
  const send = (id, type, begin, end) => turn.receive({ id, type, text: '后来又加了状态检查。', begin, end }, false, false);
  send('a', 'partial', 1000, null);
  send('b', 'final', 5000, 8000);
  assert.equal(turn.ended, undefined);
  assert.equal(send('a', 'final', 1000, 4000).committed.length, 2);
  assert.equal(turn.ended, 8000);
});

test('换题时往前留的那一段里开了口的，字晚到也收', () => {
  const turn = new VoiceTurn();
  const send = (id, begin) => turn.receive({ id, type: 'final', text: '后来又加了状态检查。', begin }, false, false);
  turn.frame(32 * 10000);
  turn.discard(1500);
  assert.equal(send('late', 8000), undefined);
  assert.equal(send('new', 9000).committed.length, 1);
  turn.discard(9000);
  assert.equal(send('before', 8900), undefined, '已经收过的不会往回退');
});

test('一段话开口到现在多久，按送出的音频算，服务没给时刻就不猜', () => {
  const turn = new VoiceTurn();
  assert.equal(turn.since(0), undefined);
  turn.frame(32000 * 4);
  assert.equal(turn.since(2500), 1500);
  assert.equal(turn.since(9000), 0);
  assert.equal(turn.since(undefined), undefined);
  assert.equal(turn.since(null), undefined);
});

test('面试官的话漏进来，按内容和起止时刻认，本人的话不吞', () => {
  const said = '你用的是乐观锁，还是悲观锁？';
  // 播报从第10秒到第13秒。漏过一次以后，短的也按漏音算。
  for (const [text, begin, end, leaked, kept] of [
    ['你用的是乐观锁。', 10100, 11200, false, false],
    ['你用的是落关锁。', 10100, 11200, false, false],
    ['乐观。', 10900, 11300, false, false],
    ['还是悲观锁。', 12000, 13100, true, false],
    ['还是悲观锁。', 12000, 13100, false, true],
    ['悲观锁。', 12700, 13400, false, true],
    ['你用的是乐观锁，还是悲观锁。', 12800, 15600, false, true],
    ['你用的是乐观锁，还是悲观锁。', 13600, 16400, false, true],
    ['你是问乐观锁还是悲观锁？乐观锁，因为冲突少。', 12900, 17000, false, true],
    ['后来又加了状态检查。', 10100, 12900, false, true],
    ['你用德是落关锁，还是杯观锁。', 10100, 13100, false, false],
    // 漏音里夹着、后面连着本人的一句短话，整段留下。
    ['你用的是乐观锁，两台机器。', 10100, 12500, true, true],
    ['你用的是乐观锁，两台机器，还是悲观锁。', 10100, 12900, true, true],
  ]) {
    const turn = new VoiceTurn();
    const send = (id, text, begin, end) => turn.receive({ id, type: 'final', text, begin, end }, true, false);
    turn.frame(32 * 10000);
    turn.play(said);
    if (leaked) send('first', '你用的是乐观锁。', 10100, 11200);
    turn.frame(32 * 3000);
    turn.played();
    turn.frame(32 * 1000);
    const result = send('x', text, begin, end);
    assert.deepEqual(result.committed, kept ? [text] : [], text + begin);
    assert.equal(result.interrupt, kept, text + begin);
  }
});

test('刚开口就听到两三个字时先不打断，看清是谁的话再说', () => {
  const turn = new VoiceTurn();
  const send = (text) => turn.receive({ id: 'a', type: 'partial', text, begin: 10100 }, true, false);
  turn.frame(32 * 10000);
  turn.play('重复提交的时候，怎么判断是同一次？');
  turn.frame(32 * 600);
  assert.equal(send('从复提').interrupt, false);
  assert.equal(send('重复提交的石').interrupt, false);
  const grown = send('重复提交的时候后来又加了一层');
  assert.deepEqual([grown.interrupt, grown.leaked, grown.partial], [true, true, '重复提交的时候后来又加了一层']);
});

test('面试官说话时只冒出一声口头语，和附和一样不算打断；接着有实在的话，整句留下', () => {
  const open = (talking = true) => {
    const turn = new VoiceTurn();
    return (id, type, text) => turn.receive({ id, type, text }, true, false, talking);
  };
  const more = '我还想补充重试。';
  for (const filler of ['那个。', '嗯，那个。', '呃，就是。', '然后。', 'Um.', 'uh', 'Well, ']) {
    const send = open();
    assert.equal(send('a', 'partial', filler).interrupt, false, filler);
    const alone = send('a', 'final', filler);
    assert.deepEqual([alone.interrupt, alone.committed, alone.partial], [false, [], ''], filler);
    // 停一下，另起一段。
    const next = send('b', 'final', more);
    assert.deepEqual([next.interrupt, next.committed], [true, [more]], filler);
    // 一口气说下去。
    const grown = open(), whole = filler + more;
    grown('a', 'partial', filler);
    assert.equal(grown('a', 'partial', whole).interrupt, true, whole);
    assert.deepEqual(grown('a', 'final', whole).committed, [whole]);
  }
  for (const text of ['那个接口是我写的。', '然后我们加了重试。', '这个不对。', '就是重试次数。', 'Um, we used Redis.', 'So we retry.', 'Well, not really.']) {
    const said = open()('a', 'final', text);
    assert.deepEqual([said.interrupt, said.committed], [true, [text]], text);
  }
  // 面试官还在想、没出声的时候，“那个”照旧算还有下文。
  const waiting = open(false)('a', 'final', '那个。');
  assert.deepEqual([waiting.interrupt, waiting.committed], [true, ['那个。']]);
});

test('面试官刚开口就听到两三个对不上题面的字：没漏过音就是本人在说，马上停；漏过音的先等等', () => {
  for (const leaky of [false, true]) {
    const turn = new VoiceTurn();
    const send = (id, type, text, begin, end) => turn.receive({ id, type, text, begin, end }, true, false);
    turn.frame(32 * 10000);
    turn.play('重复提交的时候，怎么判断是同一次？');
    turn.frame(32 * 2000);
    if (leaky) assert.deepEqual(send('echo', 'final', '重复提交的时候。', 10100, 11300).committed, []);
    assert.equal(send('a', 'partial', '还有个', 11400).interrupt, !leaky);
    assert.equal(send('a', 'partial', '还有个状态检查', 11400).interrupt, true);
    assert.deepEqual(send('a', 'final', '还有个状态检查。', 11400, 13500).committed, ['还有个状态检查。']);
  }
});

test('刚打断面试官就开口，先当漏音等着的那两个字，终稿改写后照样多等一会儿', () => {
  const turn = new VoiceTurn();
  turn.frame(32000);
  turn.play('我想先听听你怎么看这个重试。');
  turn.frame(16000);
  turn.played();
  assert.equal(turn.receive({ id: 'a', type: 'partial', text: '我先' }, false, false).partial, '', '还分不清是不是漏音，先不进草稿');
  assert.deepEqual(turn.receive({ id: 'a', type: 'final', text: '等等再说。' }, false, false).committed, ['等等再说。']);
  assert.equal(turn.revisedShort, true);
});
