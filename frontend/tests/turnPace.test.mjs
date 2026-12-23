import assert from 'node:assert/strict';
import test from 'node:test';
import { TurnPace, isFiller, spokenSeconds } from '../src/product/turnPace.ts';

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

test('停过两次两秒就按这个习惯等，只看最近三答', () => {
  const pace = new TurnPace(), whole = '我负责超时以后的重试和去重，用请求号判断是不是同一次提交。';
  assert.equal(pace.wait(whole).submit, 0);
  pace.resumed(2000);
  assert.equal(pace.wait(whole).submit, 0, '偶尔停一次不算习惯');
  pace.resumed(2100);
  assert.equal(pace.wait(whole).submit, 3130);
  // 平时一停就备追问。白备过两份的，等停得比平时久了再备最后一份。
  assert.equal(pace.wait(whole).prepare, 0);
  assert.deepEqual(pace.wait(whole, 0, true), { submit: 3200, prepare: 2200, speak: 4000, half: false });
  // 换气那么短的停顿不算。
  pace.resumed(600);
  assert.equal(pace.wait(whole).submit, 3130);
  pace.answered();
  pace.answered();
  assert.equal(pace.wait(whole).submit, 3130);
  pace.answered();
  assert.equal(pace.wait(whole).submit, 0);
});

test('交了卷才接着说的，一次就记住，最多等六秒', () => {
  const pace = new TurnPace();
  pace.resumed(2000, true);
  assert.equal(pace.wait('这一步是我自己加的，上线以后没有再出现。').submit, 3000);
  pace.resumed(9000, true);
  assert.equal(pace.wait('这一步是我自己加的，上线以后没有再出现。').submit, 6000);
});

test('自我介绍没讲够就多等，自己说了讲完就不等', () => {
  const pace = new TurnPace(), start = '你好，我叫小明，学计算机的。';
  assert.deepEqual(pace.wait(start, 45), { submit: 3500, prepare: 1500, speak: 4300, half: false });
  assert.equal(pace.wait(start + '大概就是这些，谢谢。', 45).submit, 0);
  assert.equal(pace.wait('我做过订单助手的接口、重试和对账，'.repeat(12) + '现在在找后端的机会。', 45).submit, 0);
  assert.equal(pace.wait(start).submit, 0);
});

test('简短的回答照常接话，长的多留一秒再出声', () => {
  const pace = new TurnPace();
  assert.equal(pace.wait('对，是我写的。').speak, 0);
  assert.equal(pace.wait('我负责超时以后的重试和去重，用请求号判断是不是同一次提交。').speak, 2600);
  assert.equal(spokenSeconds('用FastAPI写接口'), 1.5);
});

test('「那个」「然后」不算有了新内容', () => {
  for (const text of ['', '嗯。', '那个。', '嗯，那个', '然后。', '对，', '好的。']) assert.equal(isFiller(text), true, text);
  for (const text of ['我还想说', '然后我们', '对，还有重试。', '不是']) assert.equal(isFiller(text), false, text);
});
