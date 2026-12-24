import assert from 'node:assert/strict';
import test from 'node:test';
import { TurnPace, isFiller, isHum, spokenSeconds } from '../src/product/turnPace.ts';

const half = (text) => new TurnPace().wait(text).half;

test('半句被听写补上句号，仍认得出没说完', () => {
  for (const text of [
    '我当时主要负责的是。', '我们用的是。', '这一步主要是。', '第二个是。', '还有一个就是。', '我的想法是。', '结论是。',
    '所以。', '但是。', '可是。', '于是。', '而且。', '要是。', '如果。', '还是。', '首先。', '另外。', '比如说。', '包括。',
    '原因在于。', '问题就出在。', '我们就把。', '然后我们就让。', '最后把结果返回给。', '我觉得。', '我认为。', '我们把它改为。',
    '订单服务和。', '这个接口非常。', '如果用户重复点击的话。', '我先查了订单，不过。', '我主要做了两件事，', '第一，去重；',
  ]) assert.equal(half(text), true, text);
});

test('结尾长得像、其实说完了的，不多等', () => {
  for (const text of [
    '是。', '不是。', '也是。', '都是。', '应该是。', '对，就是。', '可以。', '没有。', '我负责后端接口。', '对，是我写的。', '两把。',
    '存在。', '这个问题确实存在。', '测试通过。', '全部通过。', '问题排除了。', '跑不过。', '方向。', '有根据。', '参与。', '水位饱和。',
    '总和。', '大概两周左右。', '我用请求号做幂等。', '以上。', '介绍完了，谢谢。', '我先查的原始记录。', '这个行为。', '没想到。',
    '做了三轮比较。', '我在。', '自己写的。', '页面也不刷新了。', '核对。', '不对。', '最后上线了。', '放在最后。', '我们同时。',
    'It retries three times.', '用的是Redis。',
  ]) assert.equal(half(text), false, text);
});

test('停过两次两秒多就按这个习惯等，只看最近三答', () => {
  const pace = new TurnPace(), whole = '我负责超时以后的重试和去重，用请求号判断是不是同一次提交。';
  assert.equal(pace.wait(whole).speak, 3200);
  pace.resumed(2400);
  assert.equal(pace.wait(whole).speak, 3200, '偶尔停一次不算习惯');
  pace.resumed(2500);
  assert.equal(pace.wait(whole).speak, 3650);
  assert.equal(pace.wait('对，是我写的。').speak, 3650);
  // 换气那么短的停顿不算。
  pace.resumed(600);
  assert.equal(pace.wait(whole).speak, 3650);
  pace.answered();
  pace.answered();
  assert.equal(pace.wait(whole).speak, 3650);
  pace.answered();
  assert.equal(pace.wait(whole).speak, 3200);
});

test('交了卷才接着说的，一次就记住，最多等六秒', () => {
  const pace = new TurnPace();
  pace.resumed(3000, true);
  assert.equal(pace.wait('这一步是我自己加的，上线以后没有再出现。').speak, 4300);
  pace.resumed(9000, true);
  assert.equal(pace.wait('这一步是我自己加的，上线以后没有再出现。').speak, 6000);
});

test('自我介绍没讲够就多等，自己说了讲完就不等', () => {
  const pace = new TurnPace(), start = '你好，我叫小明，学计算机的。';
  assert.deepEqual(pace.wait(start, 45), { half: false, speak: 4300 });
  assert.equal(pace.wait(start + '大概就是这些，谢谢。', 45).speak, 3200);
  assert.equal(pace.wait('我做过订单助手的接口、重试和对账，'.repeat(12) + '现在在找后端的机会。', 45).speak, 3200);
  assert.equal(pace.wait(start).speak, 0);
});

test('简短的回答照常接话，讲了超过三秒的至少静3.2秒再出声', () => {
  const pace = new TurnPace();
  assert.equal(pace.wait('对，是我写的。').speak, 0);
  assert.equal(pace.wait('我负责超时以后的重试和去重，用请求号判断是不是同一次提交。').speak, 3200);
  assert.equal(spokenSeconds('用FastAPI写接口'), 1.5);
});

test('「那个」「然后」不算有了新内容', () => {
  for (const text of ['', '嗯。', '那个。', '嗯，那个', '然后。', '对，', '好的。']) assert.equal(isFiller(text), true, text);
  for (const text of ['我还想说', '然后我们', '对，还有重试。', '不是']) assert.equal(isFiller(text), false, text);
});

test('答“是不是”的短句说完就交，确实没说完的照样等', () => {
  for (const text of [
    '肯定是。', '当然是。', '那肯定是。', '这个一直是。', '基本上是。', '本来就是。', '不一定是。', '不完全是。', '大部分是。', '我觉得是。',
    '最后求和。', '最后加权求和。', '取两项之和。', '我也这么觉得。', '我也觉得。', '我也这么认为。',
    '对的。', '是的。', '没有。', '不会。', '用的是Redis。', '然后就通过了。',
  ]) assert.equal(half(text), false, text);
  for (const text of [
    '因为当时是', '主要是', '然后最后', '我们用的是', '问题肯定是', '我们一直是', '然后根据', '请求和', '业务需求和', '所以我觉得',
  ]) assert.equal(half(text), true, text);
});

test('英文的口头语不算新内容，停在连接词、介词、冠词上不算说完', () => {
  for (const text of ['um', 'Uh, um.', 'Er...', 'Hmm.', 'Okay.', 'Yeah.', 'Well,', 'Ok, so']) assert.equal(isFiller(text), true, text);
  for (const text of ['Error.', 'also', 'So we retry.', 'Yeah, I wrote it.']) assert.equal(isFiller(text), false, text);
  const began = performance.now();
  assert.equal(isFiller('u' + 'm'.repeat(4000) + ' uh ' + 'hmm '.repeat(500) + '然后我们'), false);
  assert.ok(performance.now() - began < 200, '拖得很长的一声不能把页面卡住');
  for (const text of ['We store the key and.', 'Because.', 'I owned the', 'We sent it to.', 'The queue was slow so', 'The reason is that.', 'We used a', '我们用的是RAG with'])
    assert.equal(half(text), true, text);
  for (const text of ['I think so.', 'I did that.', 'It took a week or so.', 'Plan A.', '方案A。', 'A.', 'We added a retry.', 'Kafka.'])
    assert.equal(half(text), false, text);
});
