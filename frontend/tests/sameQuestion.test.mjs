import test from 'node:test';
import assert from 'node:assert/strict';
import { answeredWithHelp, askedOf, covers, pointTitle, sameQuestion, stepsOf, titleOf, unfinished } from '../src/product/sameQuestion.ts';

const root = (hint, asked) => ({ question_id: 'q1', question: '消息先到了，`订单`还没提交，会怎样？', hint, ...(asked ? { asked } : {}) });
const rows = [
  { turn_id: 'a', question: '好，接着说。消息先到了，订单还没提交，会怎样？', answer: '不确定。', root: root(0) },
  { turn_id: 'b', question: '没关系，先看一步：队列会等数据库吗？', answer: '不会等。', root: root(1, '先看一步：队列会等数据库吗？') },
  { turn_id: 'c', question: '换个说法：那先做哪一步？', answer: '先落库。 ', root: root(1, '那先做哪一步？') },
  { turn_id: 'd', question: '你怎么验证？', answer: '写脚本。', root: { question_id: 'd', question: '你怎么验证？', hint: 0 } },
];

test('同一道题的几次回答并到一起，写清先后和中间给的提示', () => {
  assert.deepEqual(sameQuestion(rows[1], rows), ['a', 'b', 'c']);
  assert.deepEqual(stepsOf(['a', 'b', 'c'], rows), [
    { turn_id: 'a', said: '不确定。', cue: '', hint: false },
    { turn_id: 'b', said: '不会等。', cue: '先看一步：队列会等数据库吗？', hint: true },
    { turn_id: 'c', said: '先落库。', cue: '那先做哪一步？', hint: false },
  ], '提示级别没再往上走的那次，只是换个问法');
});

test('只答过一次又没提示的，不摆过程', () => {
  assert.deepEqual(sameQuestion(rows[3], rows), ['d']);
  assert.deepEqual(stepsOf(['d'], rows), []);
  assert.deepEqual(stepsOf(['a', '不在这场'], rows), [], '有一次找不到就退回原来的引文');
  assert.equal(stepsOf(['b'], rows).length, 1, '作答前就给了提示的要写出来');
});

test('旧记录没有原题，照原来的题面和单次回答显示', () => {
  const old = { turn_id: 'x', question: '`handle`为什么先查？', answer: '防重复。' };
  assert.equal(titleOf(old), 'handle为什么先查？');
  assert.equal(askedOf(old), titleOf(old));
  assert.deepEqual(sameQuestion(old, [old, { ...old, turn_id: 'y' }]), ['x']);
  assert.ok(covers({ turn_id: 'x' }, 'x') && !covers({ turn_id: 'x' }, 'y'));
  assert.equal(pointTitle({}, titleOf(old)), 'handle为什么先查？');
  assert.equal(titleOf(rows[0]), '消息先到了，订单还没提交，会怎样？', '标题不带接话');
});

test('提示后答出只写在答出来的题上', () => {
  assert.ok(answeredWithHelp({ grade: 'partial', assisted: { level: 1 } }));
  assert.ok(!answeredWithHelp({ grade: 'unsure', assisted: { level: 2 } }));
  assert.ok(!answeredWithHelp({ grade: 'clear' }) && !answeredWithHelp(undefined));
});

test('没讲评成和没复核成分开说', () => {
  assert.deepEqual(unfinished([{ turns: ['a'], reason: '原答过长。' }, { turns: ['b'], reason: '超时了。', check: true }, { turns: ['c'], reason: '超时了。', check: true }]),
    { unread: ['原答过长'], unchecked: ['超时了'] });
  assert.deepEqual(unfinished(), { unread: [], unchecked: [] });
});
