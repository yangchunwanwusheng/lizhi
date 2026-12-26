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
const { can, duties, hushedProjects, materials, pastOf, recognize, sourceText, sourceUrl, standing } = await load('casefile.ts');
const { becauseText, droppedOf, keptOf, notedOf, pairOf, settledText, sidesOf, triedText, trialText, tryingOf } = await load('approach.ts');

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

test('撤回和停用的项目在档案里标得出来，同名的分不清就不标', () => {
  const item = (id, title, state) => ({ id, title, text: '', state });
  const groups = (...items) => [{ kind: 'project', title: '项目', items }];
  assert.deepEqual(hushedProjects(groups(item('project:1', '问答助手', 'withdrawn'), item('project:2', '订单助手', 'on'), item('project:3', '网关', 'muted'), item('limits:1', '订单助手', 'withdrawn'))),
    { 问答助手: 'withdrawn', 网关: 'muted' });
  assert.deepEqual(hushedProjects(groups(item('project:1', '问答助手', 'withdrawn'), item('project:2', '问答助手', 'on'))), {});
});
test('更正过的分工按项目编号取出来，没更正的不动', () => {
  const item = (id, text, note) => ({ id, title: '订单台', text, note, state: 'on' });
  const groups = [{ kind: 'project', title: '项目', items: [
    item('project:p-p1', '只做了网关', '按你的更正。旧的说法不再给面试官。'), item('project:p-p2', '负责检索', '按你更正后的分工。'),
    item('project:p-p3', '负责前端', ''), item('project:turn-9', '别的', '按你更正后的分工。'), item('limits:p-p3', '不算', '按你的更正。旧的说法不再给面试官。')] }];
  assert.deepEqual(duties(groups), { p1: '只做了网关', p2: '负责检索' });
  assert.deepEqual(duties([]), {});
});
test('记进案卷的话只取那一句，不把整条数据摆上去', () => {
  assert.deepEqual(notedOf({ state: 'done', noted: [{ id: 'note:1', line: '记下了你说的“先给场景”，下一场面试官看得到。' }] }), ['记下了你说的“先给场景”，下一场面试官看得到。']);
  assert.deepEqual(notedOf({ state: 'done', noted: ['早先存下的整句'] }), ['早先存下的整句']);
  assert.deepEqual(notedOf(), []);
});
test('依据连成一句话，按过的按钮不说成“你说过”', () => {
  assert.equal(becauseText(['先给个场景再问', '按了“再提示一点”']), '因为你说过“先给个场景再问”，还按了“再提示一点”。');
  assert.equal(becauseText(['按了“再提示一点”']), '因为你按了“再提示一点”。');
  assert.equal(becauseText(['你点了：题目太难']), '因为你点了“题目太难”。');
  assert.equal(becauseText(['讲慢一点', '你点了：提示多一点']), '因为你说过“讲慢一点”，还点了“提示多一点”。');
  assert.equal(becauseText(['第一句', '第二句', '第三句']), '因为你说过“第一句”“第二句”。', '最多摆两句');
  assert.equal(becauseText(), '');
});
test('试用中的不算已经留下，定了以后只在一处出现', () => {
  const items = [{ id: '1', line: '先说结论', state: 'trying', session_id: 's' }, { id: '2', line: '一次一问', state: 'on', session_id: 's' }, { id: '3', line: '先说步骤', state: 'trying', session_id: '更早' }];
  const learning = { state: 'done', trying: [{ id: '1', line: '先说结论' }, { id: '9', line: '列表里还没有的' }] };
  assert.deepEqual(keptOf(items, learning, 's').map((i) => i.id), ['2']);
  assert.deepEqual(tryingOf(items, learning, 's').map((i) => [i.id, i.state]), [['1', 'trying'], ['9', 'trying']]);
  assert.deepEqual(tryingOf(items, { state: 'done' }, 's').map((i) => i.id), ['1'], '旧返回里没有这一项时按出自哪一场认');
  assert.deepEqual(tryingOf([{ ...items[0], state: 'off' }], { state: 'done', trying: learning.trying.slice(0, 1) }, 's'), []);
  assert.deepEqual(tryingOf([], undefined, 's'), []);
  const after = [{ ...items[0], state: 'on' }, items[1]];
  assert.deepEqual(keptOf(after, { ...learning, kept: [{ id: '2' }] }, 's').map((i) => i.id), ['2', '1'], '定完还看得到，不会点完就不见');
});

test('两种问法左右分开，只写答得怎么样，不算比例', () => {
  const rows = [{ question: '先说`handle`的步骤', used: true, went: 'clear' }, { question: '为什么？', used: false, went: 'stuck' }, { question: '再说一步', used: true, went: '以后才有的' }];
  const [fresh, old] = sidesOf({ id: 'a', line: '', state: 'trying', rows });
  assert.deepEqual(fresh.rows.map((r) => [r.question, r.went]), [['先说handle的步骤', '讲清了'], ['再说一步', '没有答']]);
  assert.deepEqual(old.rows.map((r) => r.went), ['没说上来']);
  assert.deepEqual(sidesOf({ id: 'a', line: '', state: 'on' }).map((s) => s.rows), [[], []]);
  assert.deepEqual(['trying', 'on', 'off', 'rejected'].map(settledText), ['', '好，下一场起都这样问。', '好，以后不这样问了。', '好，以后不这样问了。']);
  assert.equal(triedText({ tryout: { tries: [{ used: { asked: 3 } }, { used: { asked: 2 } }] } }), '试了2场，这样问过5问。');
  assert.equal(triedText({ tryout: null }), '');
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

const { rememberPage, webSources } = await load('webSource.ts');
test('往期按场次收好，总开关关着也翻得到，单独打开的放在最前', () => {
  const row = (id, state, at) => ({ id, title: id, text: '', state, at });
  const past = (state, rest) => [row('past', state), ...rest];
  const talks = (state) => [row('past:a', state, '2026-12-20T03:00:00Z'), row('past:b', state, '2026-12-22T03:00:00Z'), row('past:c', state, '2026-12-22T03:00:00Z'), row('gap:1', state, '2026-12-23T03:00:00Z')];
  const off = pastOf(past('muted', talks('muted')), '后端');
  assert.deepEqual([off.open, off.count, off.parts.map((p) => [p.title, p.items.length])], [false, 4, [['12月22日 · 后端', 2], ['12月20日 · 后端', 1], ['以前想错的', 1]]]);
  const alone = pastOf(past('muted', [...talks('muted').slice(1), row('past:z', 'on', '2026-12-20T03:00:00Z')]));
  assert.deepEqual(alone.parts.map((p) => [p.title, p.items.map((i) => i.id)]), [['你单独打开的', ['past:z']], ['12月22日', ['past:b', 'past:c']], ['以前想错的', ['gap:1']]]);
  const on = pastOf(past('on', talks('on')), '后端');
  assert.deepEqual(on.parts.map((p) => [p.title, p.items.length]), [['12月22日 · 后端', 2], ['12月20日 · 后端', 1], ['以前想错的', 1]]);
  const twice = pastOf(past('on', [row('past:a', 'on', '2026-12-22T03:00:00Z'), row('past:b', 'on', '2026-12-22T08:30:00Z')]));
  assert.equal(new Set(twice.parts.map((p) => p.title)).size, 2, '同一天两场分得开');
  assert.equal(pastOf([row('x', 'on')]).parts[0].title, '', '别的材料照常平铺');
});
test('网页读来的栏目带上网址，本人改写过就不带', () => {
  rememberPage({ text: '负责订单交付。', role: '后端工程师', company: '云上仓储' }, 'https://example.com/job');
  const d = { role: '后端工程师', company: '别家', jd: '负责订单交付。', company_context: '' };
  assert.deepEqual(webSources(d), { role: { url: 'https://example.com/job' }, jd: { url: 'https://example.com/job' } });
  assert.deepEqual(webSources({ ...d, role: '', jd: '负责订单交付，还有对账。' }), {});
  rememberPage({ kind: 'search', text: '检索摘要' }, 'https://example.com/s');
  assert.deepEqual(webSources({ ...d, role: '', jd: '检索摘要' }), {});
});

test('没有可对照的两种问法，“同一处，换了怎么问”整块不出现', () => {
  assert.equal(pairOf({ before: '为什么用锁？', after: '两个请求同时进来，先发生什么？' }), true);
  for (const trial of [undefined, null, {}, { before: '为什么用锁？' }, { before: '  ', after: '换了问法' }, { before: '为什么用锁？', after: '为什么用锁？ ' }]) assert.equal(pairOf(trial), false);
});
