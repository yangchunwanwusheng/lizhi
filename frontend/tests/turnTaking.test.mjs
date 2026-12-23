// 什么时候算说完、什么时候轮到面试官。声音、识别和时间都是合成的，不联网，也不真的等。
import assert from 'node:assert/strict';
import test from 'node:test';
import { openCall } from './callHarness.mjs';

const LONG = '我负责超时以后的重试和去重，用请求号判断是不是同一次提交，重复的直接返回第一次的结果。';
const MORE = '后来又加了一层状态检查，已经支付的订单不会再走一遍。';

// 录像时不能提前备追问，下面每条在两种情况下都要成立。
for (const prepare of [true, false]) {
  const when = prepare ? '' : '（录像时）';

  test('停下来想的时候不应声，交了卷、确实没再说才应' + when, async () => {
    const c = await openCall({ prepare });
    c.converse();
    await c.greet();
    await c.say(LONG, 9000);
    await c.quiet(9000);
    assert.equal(c.submitted.length, 1);
    const [ack] = c.sounds('ack');
    assert.ok(ack.at >= c.submitted[0].at && ack.at - c.silentFrom >= 2500, `末音后${ack.at - c.silentFrom}毫秒就应声了`);
    assert.ok(ack.at < c.sounds('question')[0].at);
    c.close();
  });

  test('听写给半句补了句号，也等人把话说完' + when, async () => {
    const c = await openCall({ prepare });
    c.converse();
    await c.say('这个项目里我当时主要负责的是。', 3000);
    await c.quiet(4500);
    assert.equal(c.submitted.length, 0);
    await c.say('订单提交这一块。', 1800);
    await c.quiet(9000);
    assert.deepEqual(c.submitted.map((s) => s.answer), ['这个项目里我当时主要负责的是。订单提交这一块。']);
    c.close();
  });

  test('自我介绍才开了个头，停三秒不算讲完' + when, async () => {
    const c = await openCall({ prepare, expected: 45 });
    c.converse();
    await c.say('你好，我叫小明，学计算机的，大三开始做后端。', 6000);
    await c.quiet(3300);
    assert.equal(c.submitted.length, 0);
    await c.say('最近半年在做一个订单助手，' + LONG, 12000);
    await c.quiet(9000);
    assert.equal(c.submitted.length, 1);
    c.close();
  });

  test('交卷半秒后又接着说，一个字不丢，面试官先不出声' + when, async () => {
    const c = await openCall({ prepare });
    c.converse();
    await c.greet();
    await c.say(LONG, 9000);
    while (!c.submitted.length) await c.quiet(20);
    await c.quiet(500);
    await c.say(MORE, 5000);
    const stopped = c.silentFrom;
    await c.quiet(12000);
    assert.deepEqual(c.submitted.map((s) => s.answer), [LONG, LONG + MORE]);
    assert.equal(c.heard, LONG + MORE);
    assert.ok(!c.log.some((x) => x.sound && x.at < stopped), '人还在说，面试官就出声了');
    assert.equal(c.sounds('question').length, 1);
    c.close();
  });

  test('面试官正要开口时人又说起来，就等他说完' + when, async () => {
    const c = await openCall({ prepare });
    c.converse();
    await c.greet();
    await c.say(LONG, 9000);
    while (!c.submitted.length) await c.quiet(20);
    // 追问这时已经在路上，还没有字。
    await c.quiet(2900);
    await c.say(MORE, 5000);
    const stopped = c.silentFrom;
    assert.equal(c.sounds('question').length, 0);
    await c.quiet(12000);
    assert.equal(c.submitted.at(-1).answer, LONG + MORE);
    assert.ok(c.sounds('question')[0].at > stopped);
    c.close();
  });

  test('句间常停两秒的人，吃过一次亏就多等一会儿' + when, async () => {
    const c = await openCall({ prepare: false });
    c.converse();
    await c.say(LONG, 9000);
    await c.quiet(2000);
    await c.say(MORE, 5000);
    await c.quiet(2000);
    await c.say('这一步是我自己加的，上线以后没有再出现重复扣款。', 5000);
    await c.quiet(2000);
    await c.say('另外我还补了对账脚本，每天夜里跑一遍，发现不一致就告警。', 5000);
    await c.quiet(12000);
    // 第一次停顿时还不了解这个人，交早了，但话并了回来；之后再停两秒就不交了。
    assert.equal(c.submitted.length, 2);
    assert.equal(c.submitted[1].answer, c.heard);
    assert.ok(c.waited() >= 2900 && c.waited() <= 3200, `等了${c.waited()}毫秒`);
    c.close();
  });
}

test('常停的人一口气答完，追问照样一停就备，不陪着多等', async () => {
  const c = await openCall({ prepare: true });
  c.converse(1500);
  await c.say(LONG, 9000);
  await c.quiet(2400);
  await c.say(MORE, 5000);
  await c.quiet(2400);
  await c.say('这一步是我自己加的，上线以后没有再出现重复扣款。', 5000);
  await c.quiet(15000);
  const before = c.log.length;
  await c.say('订单超时没支付，我用定时任务扫出来改成取消，再把库存加回去。', 6000);
  await c.quiet(9000);
  const [drafted] = c.log.slice(before).filter((x) => x.prepare);
  assert.ok(c.waited() >= 3400, '按他的习惯多等一会儿再交');
  // 追问要想三秒多。等交了卷才开始想，就平白多静两三秒。
  assert.ok(drafted && drafted.at - c.silentFrom <= 1000, `末音后${drafted?.at - c.silentFrom}毫秒才开始备`);
  c.close();
});

test('一答里停了好几次，真说完那次仍有追问可用', async () => {
  const c = await openCall({ prepare: true });
  c.converse(1500);
  for (const text of [LONG, MORE, '这一步是我自己加的，上线以后没有再出现重复扣款。', '另外还补了对账脚本，每天夜里跑一遍。']) {
    await c.say(text, 5000);
    await c.quiet(2400);
  }
  await c.say('发现不一致就告警。', 2000);
  await c.quiet(9000);
  assert.equal(c.submitted.length, 1);
  // 每停一次就备一份的话要五份，服务端一答只收三份，最后真说完时反而没有。
  const drafted = c.log.filter((x) => x.prepare).map((x) => x.at - c.silentFrom);
  assert.equal(drafted.length, 3);
  assert.ok(drafted[2] > 2000 && drafted[2] < c.waited(), `末音后${drafted[2]}毫秒备的`);
  c.close();
});

test('答得干脆的人不陪着等，习惯变了也很快跟上', async () => {
  const c = await openCall();
  c.converse(1500);
  await c.say(LONG, 9000);
  await c.quiet(2000);
  await c.say(MORE, 5000);
  await c.quiet(15000);
  const waits = [];
  for (const text of ['对，是我写的。', '大概两周左右。', '没有，后来改掉了。', LONG]) {
    await c.say(text, text === LONG ? 9000 : 1000);
    await c.quiet(15000);
    waits.push(c.waited());
  }
  assert.deepEqual(waits.slice(2), [1350, 1350]);
  c.close();
});

test('完整的回答照旧，不因为这些保护变慢', async () => {
  for (const [text, ms, prepare, wait] of [
    ['对，是我写的。', 900, true, 1350],
    ['对，是我写的。', 900, false, 1350],
    [LONG, 9000, true, 3200],
    [LONG, 9000, false, 1350],
    [LONG.slice(0, -1), 9000, false, 3050],
    ['我介绍完了，谢谢。', 1800, false, 1350],
  ]) {
    const c = await openCall({ prepare, expected: text.startsWith('我介绍') ? 45 : 0 });
    await c.say(text, ms);
    await c.quiet(9000);
    assert.equal(c.waited(), wait, text);
    c.close();
  }
});

test('短答交了卷马上应声，追问备好就问', async () => {
  const c = await openCall();
  c.converse();
  await c.greet();
  await c.say('对，是我写的。', 900);
  await c.quiet(9000);
  const at = c.submitted[0].at;
  assert.ok(c.sounds('ack')[0].at - at < 50);
  assert.ok(c.sounds('question')[0].at - at < 3700, '比模型和合成要的时间多等了');
  c.close();
});

test('只应了一声不算接着说', async () => {
  const c = await openCall();
  c.converse();
  await c.greet();
  await c.say(LONG, 9000);
  while (!c.submitted.length) await c.quiet(20);
  await c.quiet(600);
  await c.say('嗯。', 300);
  await c.quiet(9000);
  assert.deepEqual(c.submitted.map((s) => s.answer), [LONG]);
  assert.equal(c.heard, LONG);
  assert.equal(c.sounds('question').length, 1);
  c.close();
});

test('说了个「那个」就停住，多等两秒半，没有下文再问', async () => {
  const c = await openCall();
  c.converse();
  await c.greet();
  await c.say(LONG, 9000);
  while (!c.submitted.length) await c.quiet(20);
  await c.quiet(2400);
  await c.say('那个', 500);
  const stopped = c.silentFrom;
  await c.quiet(9000);
  assert.equal(c.submitted.length, 1);
  assert.ok(c.sounds('question')[0].at - stopped >= 2000);
  c.close();
});

test('旁边一直有声音却没有字，最多再等三秒', async () => {
  const c = await openCall();
  c.converse();
  await c.greet();
  await c.say(LONG, 9000);
  while (!c.submitted.length) await c.quiet(20);
  const at = c.submitted[0].at;
  await c.quiet(400);
  await c.noise(12000);
  assert.equal(c.submitted.length, 1);
  const waited = c.sounds('question')[0].at - at;
  assert.ok(waited > 3000 && waited < 7500, `交卷后${waited}毫秒才开口`);
  c.close();
});

test('面试官刚开口，其实本人先小声接着说了，算接着答上一问', async () => {
  const c = await openCall();
  c.converse();
  await c.greet();
  await c.say(LONG, 9000);
  while (!c.submitted.length) await c.quiet(20);
  await c.quiet(3300);
  assert.equal(c.sounds('question').length, 0);
  await c.say(MORE, 5000, 0.005);
  await c.quiet(1000);
  assert.equal(c.sounds('question').length, 1);
  assert.equal(c.overlapped, true);
  assert.equal(c.answer, MORE);
  c.close();
});

test('上一答的识别结果来晚了，不算接着说，也不算回答新问题', async () => {
  const c = await openCall();
  c.converse();
  await c.greet();
  const began = c.sentMs();
  await c.say(LONG, 9000);
  while (!c.sounds('question').length) await c.quiet(20);
  c.asr('final', 'late', '请求号判断是不是同一次。', began + 4000);
  await c.quiet(500);
  assert.equal(c.heard, LONG);
  assert.equal(c.answer, '');
  assert.equal(c.call.talking.value, true);
  c.close();
});

test('听完问题才开口的，算回答新问题', async () => {
  const c = await openCall();
  c.converse();
  await c.greet();
  await c.say(LONG, 9000);
  while (!c.sounds('question').length) await c.quiet(20);
  await c.quiet(1500);
  await c.say(MORE, 5000);
  await c.quiet(1000);
  assert.equal(c.overlapped, false);
  c.close();
});

test('自己点了说完、暂停或进工作台，仍然马上闭麦', async () => {
  const c = await openCall();
  await c.say(LONG, 9000);
  await c.quiet(900);
  c.call.block(true);
  await c.say(MORE, 3000);
  await c.quiet(9000);
  assert.equal(c.heard, LONG);
  assert.equal(c.submitted.length, 0);
  c.close();
});

test('交卷没送成，接着说的话并在一起再交，没有新的话就不自动重交', async () => {
  for (const more of [MORE, '']) {
    const c = await openCall();
    c.onSubmit = async () => {
      c.call.handOver();
      await new Promise((resolve) => setTimeout(resolve, 2000));
      c.call.release();
    };
    await c.say(LONG, 9000);
    while (!c.submitted.length) await c.quiet(20);
    await c.quiet(500);
    if (more) await c.say(more, 5000);
    await c.quiet(9000);
    assert.deepEqual(c.submitted.map((s) => s.answer), more ? [LONG, LONG + more] : [LONG]);
    c.close();
  }
});
