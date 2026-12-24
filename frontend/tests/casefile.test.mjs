// 贴进来的东西认成仓库、网页还是一段话；条目状态认不出时不谎称可用；学到的面法和没采用的分清楚。
import test from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { fileURLToPath } from 'node:url';

globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
async function load(name) {
  const { outputFiles } = await build({ entryPoints: [fileURLToPath(new URL('../src/product/' + name, import.meta.url))], bundle: true, write: false, format: 'esm', logLevel: 'error', define: { 'import.meta.env': '{}' } });
  return import('data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64'));
}
const { can, materials, recognize, sourceText, sourceUrl, standing } = await load('casefile.ts');
const { droppedOf, keptOf, trialText } = await load('approach.ts');

test('四家公开仓库的地址都认得，指到某个文件也算这个仓库', () => {
  for (const [raw, url] of [
    ['https://github.com/someone/order-helper', 'https://github.com/someone/order-helper'],
    ['github.com/someone/order-helper/', 'https://github.com/someone/order-helper'],
    ['https://github.com/someone/order-helper/blob/main/app/retry.py#L3', 'https://github.com/someone/order-helper'],
    ['https://gitcode.com/someone/order-helper.git', 'https://atomgit.com/someone/order-helper'],
    [' https://atomgit.com/someone/order-helper ', 'https://atomgit.com/someone/order-helper'],
    ['http://www.gitee.com/someone/order-helper', 'https://gitee.com/someone/order-helper'],
  ]) assert.deepEqual(recognize(raw), { kind: 'repo', url }, raw);
  assert.equal(recognize('https://github.com/someone').kind, 'wrong');
});

test('招聘网址当网页，带登录令牌的不收，多个链接一个个来', () => {
  assert.deepEqual(recognize('https://careers.example.com/job/12'), { kind: 'page', url: 'https://careers.example.com/job/12' });
  assert.equal(recognize('https://example.com/a?token=abc').kind, 'wrong');
  assert.equal(recognize('https://github.com/a/b\nhttps://github.com/c/d').kind, 'wrong');
  assert.equal(recognize('   ').kind, 'empty');
});

test('一段话先猜用途，短的当成说给面试官听', () => {
  assert.deepEqual(recognize('我说话慢，别急着打断'), { kind: 'text', use: 'note' });
  assert.deepEqual(recognize('岗位职责：负责异步任务调度'), { kind: 'text', use: 'jd' });
  assert.deepEqual(recognize('公司介绍：做跨境物流的'), { kind: 'text', use: 'company' });
  assert.equal(recognize('我的项目在https://github.com/a/b 里，想多聊重试').kind, 'text');
});

test('状态认不出就按看不到处理；出处两种写法都能显示', () => {
  assert.deepEqual(['on', 'muted', 'off', 'corrected', 'withdrawn', 'out', 'brand_new', undefined].map(standing),
    ['on', 'muted', 'muted', 'corrected', 'withdrawn', 'outside', 'outside', 'on']);
  assert.equal(sourceText({ source: '简历', at: '2026-12-23T03:00:00Z' }), '简历 · 12月23日');
  assert.equal(sourceText({ source: { label: '招聘网页', url: 'https://example.com/job' } }), '招聘网页');
  assert.equal(sourceText({}), '');
  assert.equal(sourceUrl({ source: { url: 'javascript:alert(1)' } }), undefined);
});

test('这一场留下的和没采用的不混在一起', () => {
  const items = [{ id: '1', line: '一次只问一句', state: 'on', session_id: 's' }, { id: '2', line: '多聊设计', state: 'off', session_id: 's' },
    { id: '3', line: '跳过反问', state: 'rejected', why: '反问时间不能动', session_id: 's' }, { id: '4', line: '别场的', state: 'on', session_id: 'x' }];
  assert.deepEqual(keptOf(items, undefined, 's').map((i) => i.id), ['1', '2']);
  assert.deepEqual(keptOf(items, { state: 'done', kept: [{ id: '4' }] }, 's').map((i) => i.id), ['4']);
  assert.deepEqual(droppedOf(items, undefined, 's'), [{ line: '跳过反问', why: '反问时间不能动' }]);
  assert.deepEqual(droppedOf(items, { state: 'done', dropped: [{ line: '语气更硬', why: '两种问法差不多' }] }, 's'), [{ line: '语气更硬', why: '两种问法差不多' }]);
  assert.equal(trialText({ wins: 2, ties: 1, losses: 0 }), '拿这场的3个时刻两种问法各问一遍，2次看起来新的更合适，1次差不多。');
  assert.equal(trialText(null), '');
});

test('能做什么听服务的，停用之后总能再打开；没给时按状态推断', () => {
  const item = (state, actions, editable) => ({ id: 'a', title: '', text: '', state, actions, editable });
  assert.deepEqual(['mute', 'use', 'correct', 'forget'].map((a) => can(item('muted', ['mute', 'forget']), a)), [true, true, false, true]);
  assert.equal(can(item('on', []), 'mute'), false, '开场后才补的只能看');
  assert.equal(can(item('on', ['correct']), 'forget'), false);
  assert.deepEqual([can(item('on', undefined, true), 'correct'), can(item('on'), 'correct'), can(item('withdrawn'), 'use')], [true, false, false]);
  assert.equal(standing('next'), 'next');
});
test('怎么面这个人不混进材料里，空的一类不出现', () => {
  const rows = materials([{ kind: 'profile', title: '关于你', items: [{ id: 'approach:1' }, { id: 'note:1' }] }, { kind: 'past', title: '往期面试', items: [] }, { kind: 'approach', title: '面法', items: [{ id: 'x' }] }]);
  assert.deepEqual(rows.map((g) => [g.kind, g.items.map((i) => i.id)]), [['profile', ['note:1']]]);
});
