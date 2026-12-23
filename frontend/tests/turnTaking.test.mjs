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
    assert.ok(ack.at >= c.submitted[0].at && ack.at - c.silentFrom >= 3200, `末音后${ack.at - c.silentFrom}毫秒就应声了`);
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
    // 模型答得再快，也不能趁这三秒开口。
    c.converse(300);
    await c.greet();
    await c.say('你好，我叫小明，学计算机的，大三开始做后端。', 6000);
    await c.quiet(3900);
    assert.equal(c.log.filter((x) => x.sound).length, 0);
    await c.say('最近半年在做一个订单助手，' + LONG, 12000);
    await c.quiet(9000);
    assert.equal(c.submitted.at(-1).answer, c.heard);
    assert.ok(c.replied() > 0);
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

  test('句间常停四秒的人，停下来面试官也晚一点才开口，想问题不另外占时间' + when, async () => {
    const c = await openCall({ prepare });
    c.converse(prepare ? 1000 : 3000);
    await c.greet();
    for (const text of [LONG, MORE, '这一步是我自己加的，上线以后没有再出现重复扣款。']) {
      await c.say(text, 5000);
      await c.quiet(4000);
    }
    assert.equal(c.sounds('question').length, 0);
    await c.say('另外我还补了对账脚本，每天夜里跑一遍，发现不一致就告警。', 5000);
    await c.quiet(15000);
    assert.equal(c.submitted.at(-1).answer, c.heard);
    // 换一问一口气答完。等他那五秒多，正好用来想下一问。
    await c.say('订单超时没支付，我用定时任务扫出来改成取消，再把库存加回去。', 6000);
    await c.quiet(15000);
    assert.ok(c.replied() >= 5400 && c.replied() <= 5900, `末音后${c.replied()}毫秒才问`);
    c.close();
  });
}

test('一答里停了好几次，提前备的名额用完了，也不多等', async () => {
  const c = await openCall({ prepare: 3 });
  c.converse();
  for (const text of [LONG, MORE, '这一步是我自己加的，上线以后没有再出现重复扣款。', '另外还补了对账脚本，每天夜里跑一遍。']) {
    await c.say(text, 5000);
    await c.quiet(2400);
  }
  await c.say('发现不一致就告警，由值班的同学处理。', 4000);
  await c.quiet(12000);
  assert.equal(c.submitted.at(-1).answer, c.heard);
  // 模型三秒、合成半秒，从照常交卷的那一刻算起。
  assert.ok(c.replied() <= 1350 + 3500 + 200, `末音后${c.replied()}毫秒才问`);
  c.close();
});

test('答得干脆的人不陪着等，习惯变了也很快跟上', async () => {
  const c = await openCall();
  c.converse(500);
  await c.greet();
  await c.say(LONG, 9000);
  await c.quiet(2400);
  await c.say(MORE, 5000);
  await c.quiet(15000);
  const waits = [];
  for (const text of ['对，是我写的。', '大概两周左右。', '没有，后来改掉了。', LONG]) {
    await c.say(text, text === LONG ? 9000 : 1000);
    await c.quiet(15000);
    waits.push(c.replied());
  }
  assert.ok(waits[0] >= 3400, '刚停过两秒多的人，下一答也多等一会儿');
  assert.ok(waits[2] <= 2500 && waits[3] <= 3300, `分别等了${waits}毫秒`);
  c.close();
});

test('终稿来得晚，已经静过的时间照算，不从头再等', async () => {
  const c = await openCall();
  c.converse(500);
  await c.greet();
  await c.say(LONG, 9000);
  await c.quiet(4000);
  await c.say(MORE, 5000);
  await c.quiet(15000);
  // 听写偶尔要五秒多才给终稿，人早就不说了。
  await c.say(LONG, 9000, 0.1, 5500);
  await c.quiet(15000);
  assert.ok(c.waited() <= 5500 + 700, `终稿到了以后又等了${c.waited() - 5500}毫秒才交`);
  assert.ok(c.replied() <= 5500 + 700 + 1100, `末音后${c.replied()}毫秒才问`);
  c.close();
});

test('说得轻、测不到音量，也按听写给的句末时刻算', async () => {
  const c = await openCall({ prepare: true });
  await c.say(LONG, 9000, 0.005);
  await c.quiet(9000);
  // 音频按包计时，最多差一包。
  assert.ok(c.waited() >= 3200 && c.waited() <= 3280, `末音后${c.waited()}毫秒交的`);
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
    ['我介绍一下，我叫小明，大三开始做后端。', 5000, false, 1350],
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
