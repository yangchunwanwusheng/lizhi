// 面试官的话分成提问、提示和解释三种，节奏变化换成一句话。字段来自后端记录，旧记录没有这些字段。
import test from 'node:test';
import assert from 'node:assert/strict';
import { hintLabel, jot, jottings, lastSpot, onCode, openingReply, progress, refsOf, replanLine, speaking, tempoLine } from '../src/product/guide.ts';

const Q = '同一个请求连着来两次，你怎么保证只建一笔订单？';
const turn = (id, extra = {}) => ({ turn_id: id, stage_id: 'knowledge', question: Q, answer: '', next_action: 'clarify', ...extra });
const hint = (id, level, text, extra) => turn(id, { followup_question: text, decision: { help: { level, asked: true } }, ...extra });

test('旧记录和普通追问都当提问', () => {
  assert.equal(speaking([], 'knowledge'), undefined);
  assert.equal(speaking([turn('a', { answer: '查单号', followup_question: '查不到呢？', decision: { intent: 'ask' } })], 'knowledge'), undefined);
});

test('提示带着级别，并留着最初那一问', () => {
  const small = '先不管并发，只来一次，你先写库还是先发消息？';
  const first = hint('a', 1, small, { answer: '不知道' });
  assert.deepEqual({ ...speaking([first], 'knowledge') }, { kind: 'hint', level: 1, tag: '提示', about: '先缩小一步', source: '', text: small, show: small, original: Q });
  const second = hint('b', 2, '消息可能到两次，第二次到会怎样？', { question: small, answer: '还是不会' });
  assert.equal(speaking([first, second], 'knowledge').original, Q, '连着提示两次，原题仍是最初那一问');
  assert.equal(speaking([first, second], 'design'), undefined, '别的环节的提示不带过来');
});

test('提示之后要时间想、又问了题意，提示还在；答了新的一句就退场', () => {
  const given = hint('a', 1, '只看一次请求呢？', { control: true, next_action: 'control' });
  const wait = turn('b', { control: true, next_action: 'wait', followup_question: '你慢慢想。' });
  const scope = turn('c', { control: true, next_action: 'control', followup_question: '我指的是订单助手。' });
  assert.equal(speaking([given, wait, scope], 'knowledge').text, '只看一次请求呢？');
  assert.equal(speaking([given, turn('d', { answer: '先写库', followup_question: '为什么？' })], 'knowledge'), undefined);
  assert.equal(speaking([{ ...given, retracted: true }], 'knowledge'), undefined);
});

test('解释写明依据，话里带着原题就不再重复一遍', () => {
  const said = (text, extra) => turn('a', { control: true, next_action: 'control', followup_question: text, decision: { explain: { kind: 'employer', source: 'none' } }, ...extra });
  const speech = speaking([said('材料里没写薪资，这个我不知道。')], 'knowledge');
  assert.deepEqual([speech.kind, speech.tag, speech.about, speech.source, speech.original], ['explain', '面试官解释', '关于公司', '材料里没写', Q]);
  assert.equal(speaking([said('幂等就是来几次结果都一样。回到刚才：' + Q)], 'knowledge').original, '');
  const later = turn('b', { control: true, next_action: 'control', followup_question: '我指的是订单助手。' });
  assert.equal(speaking([said('这个我不知道。'), later], 'knowledge'), undefined, '解释过去了就回到原题');
});

test('问自己说得对不对时，来源标签说的是怎么判断的，不说材料里没写', () => {
  const said = (source, text) => speaking([turn('a', { control: true, next_action: 'control', followup_question: text, decision: { reply: text, explain: { kind: 'check', source } } })], 'knowledge');
  assert.deepEqual([said('run', '这句我不凭印象说，真跑一遍再告诉你。').about, said('run', '这句我不凭印象说，真跑一遍再告诉你。').source], ['核对你的说法', '跑完告诉你']);
  assert.equal(said('none', '这一句我现在拿不准，不随口说对。').source, '');
  assert.equal(said('material', '对，代码里就是先减再判断的。').source, '依据你的材料');
});

test('把题放下的那句不挂提示标签', () => {
  const left = turn('a', { control: true, next_action: 'control', followup_question: '没关系，这题先放下。你做过哪项取舍？', decision: { help: { level: 0, asked: true, let_go: true } } });
  assert.equal(speaking([left], 'knowledge'), undefined);
});
test('解释那一块只摆解释，末尾带着的题不管一不一样都不摆', () => {
  const said = (line) => turn('a', { control: true, next_action: 'control', followup_question: '幂等就是来几次都一样。' + line, decision: { reply: '幂等就是来几次都一样。', explain: { kind: 'term', source: 'general' } } });
  assert.equal(speaking([said('回到刚才那题，' + Q)], 'knowledge').show, '幂等就是来几次都一样。');
  assert.equal(speaking([said('那第二次来的时候你先查什么？')], 'knowledge').show, '幂等就是来几次都一样。');
  const bare = turn('a', { control: true, next_action: 'control', followup_question: '抖动就是多等零点几秒。回到刚才的代码，如果反过来，哪种输入会不一样？', decision: { explain: { kind: 'term', source: 'general' } } });
  const speech = speaking([bare], 'knowledge');
  assert.deepEqual([speech.show, speech.original], ['抖动就是多等零点几秒。', ''], '没有分开给时自己去掉末尾的题，原题也不摆第二遍');
  const only = turn('a', { control: true, next_action: 'control', followup_question: '你是想问重试几次吗？', decision: { explain: { kind: 'check', source: 'general' } } });
  assert.equal(speaking([only], 'knowledge').show, '你是想问重试几次吗？', '整句就是一问时照样显示');
});
test('先回应再问的，回应单列成小字', () => {
  const last = turn('a', { decision: { reply: '先不管并发。' } });
  assert.equal(openingReply('先不管并发。只来一次会怎样？', last), '先不管并发。');
  assert.equal(openingReply('只来一次会怎样？', last), '');
  assert.equal(openingReply('先不管并发。', last), '', '整句都是回应就不拆');
  assert.equal(openingReply(Q, undefined), '');
});

test('换了话题，屏幕上那段代码就收起；又引用回来就打开', () => {
  const asked = turn('a', { answer: '先查单号', followup_question: '为什么？' });
  const left = turn('b', { answer: '不清楚', followup_question: '换个方向，你怎么验证的？', decision: { probe: 'pivot' } });
  assert.equal(onCode([], 'knowledge'), true, '第一问就在问这段代码');
  assert.equal(onCode([asked], 'knowledge'), true);
  assert.equal(onCode([asked, left], 'knowledge'), false);
  assert.equal(onCode([asked, left, turn('c', { answer: '跑过', followup_question: '跑了几次？' })], 'knowledge'), false, '顺着新话题追问，仍然没在看代码');
  assert.equal(onCode([left, turn('c', { answer: '跑过', followup_question: '那create_order里呢？' })], 'knowledge', 'create_order'), true);
  assert.equal(onCode([left, turn('c', { answer: '跑过', evidence_ids: ['src'] })], 'knowledge'), true);
  assert.equal(onCode([left], 'design'), true, '别的环节不算');
});

test('提示按钮的字跟着级别走', () => assert.deepEqual([0, 1, 2, 3].map(hintLabel), ['给点提示', '再提示一点', '直接讲给我听', '这题讲过了']));

test('换档和重排各说一句，没变就不说', () => {
  assert.equal(tempoLine({ gear: 'deep', why: '最近两次都讲清了。', changed: true }), '最近两次都讲清了，接下来聊深一点。');
  assert.equal(tempoLine({ gear: 'deep', why: '最近两次都讲清了', changed: false }), '');
  assert.equal(tempoLine(), '');
  const change = (title, from, to) => ({ id: title, title, from, to });
  assert.equal(replanLine({ why: '这一块你讲得稳', changes: [change('岗位基础', 8, 4), change('系统设计', 6, 10)] }), '这一块你讲得稳，系统设计多留4分钟。');
  assert.equal(replanLine({ why: '前面聊得久', changes: [change('动机与协作', 5, 3)] }), '前面聊得久，动机与协作少聊2分钟。');
  assert.equal(replanLine({ why: '没变', changes: [] }), '');
});

test('进度说清第几段、还剩几段、下一段', () => {
  const stages = ['自我介绍', '岗位基础', '系统设计'].map((title) => ({ id: title, title }));
  const at = (index, outlook) => progress({ agenda: { index, plan: { stages } }, outlook });
  assert.deepEqual(at(0), { here: '第1段', left: '还剩2段', next: '岗位基础', spoken: '第1段，共3段' });
  assert.equal(at(1, { index: 2, total: 3, minutes_left: 9, next: '系统设计（重点）' }).next, '系统设计（重点）');
  assert.deepEqual([at(2).left, at(2).next], ['最后一段', '']);
});

test('本子只记原话，提示后答出的标出来', () => {
  const long = '嗯这个问题挺有意思的。我先查单号有没有处理过，处理过就返回旧结果。后来大家觉得还行。加了唯一索引，因为两个请求可能同时到。';
  const kept = jot(long);
  for (const part of kept.split('……')) assert.ok(long.includes(part), part);
  assert.ok(kept.includes('唯一索引') && !kept.includes('挺有意思'));
  const rows = [turn('a', { answer: '先查单号。' }), hint('stuck', 1, '只看一次请求呢？', { control: true, control_text: '想不起来。' }), turn('b', { answer: '加唯一索引。', assisted: { level: 1 } }), turn('c', { answer: '想想', next_action: 'wait' }),
    turn('d', { answer: '不算', retracted: true })];
  const stages = [{ id: 'knowledge', title: '岗位基础' }];
  assert.deepEqual(jottings(rows, stages).map((r) => [r.id, r.aided]), [['a', false], ['b', true]]);
  assert.deepEqual(lastSpot(rows, stages), { stage: '岗位基础', quote: '加唯一索引。' });
  assert.equal(lastSpot([], stages), undefined);
});

test('参考材料只看问出这一句的那一轮', () => {
  const refs = [{ id: 'review:1', kind: 'past', title: '上一场没说清的重试条件' }];
  assert.deepEqual(refsOf([turn('a', { decision: { case_refs: refs } })], 'knowledge'), refs);
  assert.deepEqual(refsOf([turn('a', { decision: { case_refs: refs } }), turn('b')], 'knowledge'), []);
});
