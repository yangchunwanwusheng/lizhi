// 面试间里一问一答怎么接。跑的是真正的页面，声音、识别和时间都是合成的。
import assert from 'node:assert/strict';
import test from 'node:test';
import { openRoom } from './roomHarness.mjs';

const LONG = '我负责超时以后的重试和去重，用请求号判断是不是同一次提交，重复的直接返回第一次的结果。';
const MORE = '后来又加了一层状态检查，已经支付的订单不会再走一遍。';

function stageServer(stage, turns = []) {
  return { state: () => structuredClone({
    mission: { id: 'm1' }, counterfactual_turns: turns,
    interview_session: { session_id: 's1', status: 'running', revision: 3, duration_minutes: 20, elapsed_seconds: 0,
      agenda: { index: 0, spent_seconds: 0, budget_seconds: 600,
        plan: { live: {}, profile: { language: 'zh' }, material: {}, stages: [stage] } } },
  }) };
}

test('walkthroughs show frozen code', async () => {
  const code = 'def price(n):\n    return n * 2';
  const stage = { id: 'project', title: '源码推演', opening: '这个函数会返回什么？',
    probe: { symbol: 'price', before_code: code, unified_diff: '', path: 'prices.py', line_start: 1 } };
  const room = await openRoom({ server: stageServer(stage) });
  assert.match(room.text(), /return n \* 2/);
  assert.doesNotMatch(room.text(), /进入代码实战/);
  await room.close();
});

test('oral and coding share the task', async () => {
  for (const id of ['code', 'vibe']) {
    const task = '给一个整数列表，返回列表中出现次数最多的数。';
    const stage = { id, title: '编程', opening: '你会怎么验证？', task_summary: task, entry_turn_id: 'invite' };
    const turn = { turn_id: 'invite', session_id: 's1', control: true, stage_id: 'knowledge', answer: '',
      next_action: 'challenge', followup_question: stage.opening };
    const room = await openRoom({ server: stageServer(stage, [turn]) });
    await room.quiet(5000);
    assert.ok(room.text().includes(task));
    await room.click(id === 'code' ? '进入代码实战' : '进入Vibe Coding');
    await room.quiet(100);
    assert.deepEqual(room.calls[0], { turn_id: 'invite', expected_revision: 3, mode: id, decision: 'enter', workbench: true });
    turn.challenge_declined = true;
    const oral = await room.refresh();
    assert.ok(oral.text().includes(task));
    assert.doesNotMatch(oral.text(), /进入代码实战|进入Vibe Coding/);
    await oral.close();
  }
});

for (const [how, leak] of [['一字不差', (text) => text], ['认错几个字', (text) => text.replace('提交', '题交').replace('判断', '盼断').replace('同一次', '童衣次')]]) {
  test('没戴耳机，面试官的话漏进麦克风，不算接着说，也不算作答：' + how, async () => {
    for (const video of [false, true]) for (const whole of [false, true]) {
      const r = await openRoom({ leak, whole, video });
      await r.say(LONG, 9000);
      const { at } = await r.asked();
      await r.quiet(15000);
      assert.equal(r.questions().length, 2, '新题只问一遍');
      assert.ok(!r.log.some((x) => x.stopped && x.at > at), '面试官被自己打断了');
      assert.match(r.heading(), /第1次追问/);
      assert.equal(r.draft(), '');
      await r.say(MORE);
      await r.quiet(15000);
      assert.deepEqual(r.answers(), [LONG, MORE]);
      await r.close();
    }
  });
}

test('漏音开头认错太多、先打断了，后来认出来是漏音，就把题再问一遍', async () => {
  const r = await openRoom();
  await r.say(LONG, 9000);
  await r.asked();
  r.hear(900, 'partial', 'echo', '从福题叫的石', r.sentMs() + 100);
  r.hear(1600, 'final', 'echo', '第1次追问，重复提交的时候。', r.sentMs() + 100, r.sentMs() + 1000);
  await r.quiet(15000);
  assert.deepEqual(r.answers(), [LONG]);
  assert.equal(r.questions().length, 3);
  assert.match(r.heading(), /第1次追问/);
  assert.equal(r.draft(), '');
  await r.close();
});

test('本人复述题目再答，整句都留着', async () => {
  const next = () => ({ followup_question: '为什么用滑动窗口？' });
  for (const [lines, wait] of [
    [['你是问为什么用滑动窗口？因为流量有突刺。'], 3400],
    [['为什么用滑动窗口？', '因为流量有突刺，固定窗口会在边界放过两倍的量。'], 3400],
    // 面试官最后一个字还没落，就已经在复述。
    [['为什么用滑动窗口？', '因为流量有突刺，固定窗口会在边界放过两倍的量。'], 2800],
  ]) {
    const r = await openRoom({ next });
    await r.say(LONG, 9000);
    await r.asked();
    await r.quiet(wait);
    for (const line of lines) {
      await r.say(line, 200 * line.length);
      await r.quiet(600);
    }
    await r.quiet(9000);
    assert.deepEqual(r.answers(), [LONG, lines.join('')]);
    await r.close();
  }
});

test('二选一的题提前答了，词在题面里也算数', async () => {
  const r = await openRoom({ next: () => ({ followup_question: '你用的是乐观锁，还是悲观锁？' }) });
  await r.say(LONG, 9000);
  await r.asked();
  await r.quiet(2600);
  await r.say('悲观锁。', 700);
  await r.quiet(9000);
  assert.deepEqual(r.answers(), [LONG, '悲观锁。']);
  await r.close();
});

test('漏音后面连着本人的话，整段留下，按本人开口的时刻算答哪一题', async () => {
  const r = await openRoom();
  await r.say(LONG, 9000);
  await r.asked();
  const begin = r.sentMs() + 100, heard = '第1次追问，重复提交的时候';
  r.hear(700, 'partial', 'mixed', heard, begin);
  r.hear(2400, 'partial', 'mixed', heard + '后来又加了一层状态检查', begin);
  r.hear(5000, 'final', 'mixed', heard + MORE, begin, begin + 4200);
  await r.quiet(15000);
  assert.deepEqual(r.answers(), [LONG, heard + MORE]);
  await r.close();
});

test('面试官开口0.8秒内接着说的并回上一答，再晚就算答新题', async () => {
  for (const video of [false, true]) for (const [late, merged] of [[200, true], [600, true], [1000, false], [2000, false]]) {
    const r = await openRoom({ video });
    await r.say(LONG, 9000);
    await r.asked();
    await r.quiet(late);
    await r.say(MORE);
    await r.quiet(15000);
    assert.deepEqual(r.answers(), merged ? [LONG + MORE] : [LONG, MORE], '晚了' + late + '毫秒');
    assert.equal(r.draft(), '');
    await r.close();
  }
});

test('并过话以后换题，上一答迟到的片段不再打断新题', async () => {
  const r = await openRoom({ video: true });
  await r.say(LONG, 9000);
  await r.until(() => r.calls.length === 1);
  await r.quiet(500);
  await r.say(MORE);
  await r.until(() => r.calls.length === 2);
  // 重交以后又出了一声，听写开了头，一直没收尾。
  const begin = r.sentMs();
  r.hear(300, 'partial', 'late', '呃', begin);
  await r.asked();
  r.hear(700, 'final', 'late', '上一答的尾巴。', begin, begin + 400);
  await r.quiet(9000);
  assert.deepEqual(r.answers(), [LONG + MORE]);
  assert.match(r.heading(), /次追问/);
  assert.equal(r.draft(), '');
  await r.close();
});

test('换了环节又接着说，题面还是刚才问的那句', async () => {
  const line = '项目先聊到这儿。线上扛过的最大一次流量是多少？';
  const r = await openRoom({ video: true, next: (_, n) => n
    ? { move_to: 'questions', followup_question: '方案聊完了，你有什么想问我的？' }
    : { move_to: 'design', followup_question: line, lead_in: '项目先聊到这儿。' } });
  await r.say(LONG, 9000);
  await r.asked();
  await r.quiet(4000);
  assert.equal(r.heading(), line);
  await r.say('峰值是每秒两千单，靠排队削下来的。', 4000);
  await r.until(() => r.calls.length === 2);
  await r.quiet(500);
  const seen = new Set(), look = r.clock.every(() => seen.add(r.heading()), 100);
  await r.say(MORE);
  await r.quiet(1000);
  r.clock.clear(look);
  assert.deepEqual([...seen], [line]);
  await r.quiet(9000);
  assert.deepEqual(r.answers(), [LONG, '峰值是每秒两千单，靠排队削下来的。' + MORE]);
  assert.match(r.heading(), /你有什么想问我的/);
  await r.close();
});

test('旁边一直有键盘声，到最长等待照样交，页面上看得见还等几秒', async () => {
  for (const [line, limit] of [['我负责超时以后的重试和去重', 9500], ['我们用的是', 15500]]) for (const video of [false, true]) {
    const r = await openRoom({ video });
    await r.say(line, 4000);
    const shown = new Set(), look = r.clock.every(() => shown.add(r.label()), 100);
    for (let i = 0; i < 40 && !r.calls.length; i++) {
      await r.noise(320);
      await r.quiet(480);
    }
    r.clock.clear(look);
    assert.deepEqual(r.calls.map((c) => c.answer), [line]);
    assert.ok(r.calls[0].at - r.silentFrom < limit, line + (r.calls[0].at - r.silentFrom));
    // 从几秒开始数，看那一阵声音落在哪儿。
    const counted = [...shown].map((s) => s.match(/没听到新的话，最多再等(\d)秒/)?.[1]).filter(Boolean);
    assert.ok(counted.length >= 4);
    assert.deepEqual(counted, ['5', '4', '3', '2', '1'].slice(-counted.length));
    await r.close();
  }
});

test('键盘声一停就照常交，自己说了要想一想的不替他交', async () => {
  const r = await openRoom();
  await r.say('我负责超时以后的重试和去重', 4000);
  await r.noise(5500);
  assert.match(r.label(), /最多再等/);
  await r.quiet(1500);
  assert.equal(r.calls.length, 1);
  await r.close();
  const s = await openRoom();
  await s.say('这个我想想。', 1500);
  await s.noise(20000);
  assert.equal(s.calls.length, 0);
  await s.close();
});

test('没等到回话就刷新，照样等到下一问', async () => {
  for (const video of [false, true]) {
    const before = await openRoom({ video });
    await before.say(LONG, 9000);
    await before.until(() => before.calls.length === 1);
    await before.quiet(100);
    const r = await before.refresh(300);
    await r.quiet(15000);
    assert.match(r.heading(), /第1次追问/);
    assert.equal(r.questions().length, 1, '下一问要念出来，只念一遍');
    assert.equal(r.draft(), '');
    assert.equal(r.alert(), undefined);
    await r.say(MORE);
    await r.quiet(15000);
    assert.deepEqual(r.answers(), [LONG, MORE]);
    await r.close();
  }
});

test('交上去又接着说，没并回就刷新，后来的话接得回来', async () => {
  const next = (_, n) => (n ? {} : { move_to: 'design', followup_question: '项目先聊到这儿。最大一次流量是多少？' });
  // 刷新回来时，回话可能还没到，也可能已经到了；这一答还可能换了环节。
  for (const video of [false, true]) for (const away of [300, 15000]) for (const moved of [false, true]) {
    const before = await openRoom({ video, think: 12000, next: moved ? next : undefined });
    const question = before.heading();
    await before.say(LONG, 9000);
    await before.until(() => before.calls.length === 1);
    await before.quiet(300);
    await before.say(MORE, 3000);
    await before.quiet(900);
    const r = await before.refresh(away);
    await r.quiet(12000);
    assert.equal(r.heading(), question);
    assert.equal(r.draft(), LONG + MORE);
    assert.deepEqual(r.calls, [], '没点说完就不替他交');
    await r.click('说完了');
    await r.quiet(20000);
    assert.deepEqual(r.answers(), [LONG + MORE]);
    assert.notEqual(r.heading(), question);
    assert.deepEqual([...r.store.keys()].filter((key) => key.startsWith('lz.draft.')), []);
    await r.close();
  }
});

test('刷新后还在等回话时接着说，照样并进去自动交', async () => {
  const before = await openRoom({ think: 12000 });
  await before.say(LONG, 9000);
  await before.until(() => before.calls.length === 1);
  await before.quiet(300);
  const r = await before.refresh(300);
  await r.quiet(1000);
  await r.say(MORE);
  await r.quiet(30000);
  assert.deepEqual(r.answers(), [LONG + MORE]);
  assert.equal(r.draft(), '');
  assert.match(r.heading(), /次追问/);
  await r.close();
});

test('交卷那次根本没送到，等够了就说清楚，再点一次能交上', async () => {
  const before = await openRoom();
  before.server.fault = 'lost';
  await before.say(LONG, 9000);
  await before.until(() => before.calls.length === 1);
  const r = await before.refresh(300);
  before.server.fault = undefined;
  await r.quiet(5000);
  assert.match(r.text(), /面试官正在思考/);
  await r.quiet(20000);
  assert.match(r.alert(), /尚未确认上次提交结果/);
  await r.click('说完了');
  await r.quiet(9000);
  assert.deepEqual(r.answers(), [LONG]);
  assert.match(r.heading(), /第1次追问/);
  await r.close();
});

test('服务端明确说没交成，刷新后不假装还在等', async () => {
  const before = await openRoom();
  before.server.fault = 503;
  await before.say(LONG, 9000);
  await before.until(() => before.alert());
  const r = await before.refresh(300);
  before.server.fault = undefined;
  await r.quiet(1500);
  assert.doesNotMatch(r.text(), /面试官正在思考/);
  assert.equal(r.draft(), LONG);
  await r.click('说完了');
  await r.quiet(9000);
  assert.deepEqual(r.answers(), [LONG]);
  await r.close();
});

test('面试官刚开口，本人只冒出一声“那个”，题照样问完', async () => {
  for (const filler of ['那个。', '嗯，那个。', 'Um.']) for (const video of [false, true]) for (const wait of [200, 1500]) {
    const r = await openRoom({ video });
    await r.say(LONG, 9000);
    const { at } = await r.asked();
    await r.quiet(wait);
    await r.say(filler, 400);
    await r.quiet(12000);
    assert.equal(r.questions().length, 2, filler + '新题只问一遍');
    assert.ok(!r.log.some((x) => x.stopped && x.at > at), filler + '面试官被打断了');
    assert.match(r.heading(), /第1次追问/);
    assert.equal(r.draft(), '');
    await r.say(MORE);
    await r.quiet(15000);
    assert.deepEqual(r.answers(), [LONG, MORE]);
    await r.close();
  }
});

test('冒出“那个”以后接着说了实在的话，照常打断，后面的话一字不少', async () => {
  for (const [wait, lines, answers] of [
    [200, ['那个，' + MORE], [LONG + '那个，' + MORE]],
    [1500, ['那个，' + MORE], [LONG, '那个，' + MORE]],
    // 停了一下另起一段，这时已经听了一秒多的新题。
    [300, ['那个。', MORE], [LONG, MORE]],
  ]) for (const video of [false, true]) {
    const r = await openRoom({ video });
    await r.say(LONG, 9000);
    const { at } = await r.asked();
    await r.quiet(wait);
    for (const line of lines) {
      await r.say(line, 200 * line.length);
      await r.quiet(900);
    }
    assert.ok(r.log.some((x) => x.stopped && x.at > at), '照常打断');
    await r.quiet(15000);
    assert.deepEqual(r.answers(), answers);
    await r.close();
  }
});

test('正要开口时本人慢慢说起来，不等题念完就停下，话并回上一答', async () => {
  for (const video of [false, true]) {
    const r = await openRoom({ video });
    await r.say(LONG, 9000);
    await r.asked();
    // 说得慢，好一会儿才认出三个字，再过几秒才说完。
    const begin = r.sentMs();
    r.hear(600, 'partial', 'slow', '还有个', begin);
    r.hear(5500, 'final', 'slow', '还有个状态检查。', begin, begin + 4700);
    await r.quiet(20000);
    assert.deepEqual(r.answers(), [LONG + '还有个状态检查。']);
    await r.close();
  }
});
