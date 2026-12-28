// 拿不准的先问一句：一次只问一条，先说看到了什么再问要不要，不替他说喜欢什么；点完照他说的来。
import test from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { fileURLToPath } from 'node:url';

globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} };
const { outputFiles } = await build({ entryPoints: [fileURLToPath(new URL('../src/product/approach.ts', import.meta.url))], bundle: true, write: false, format: 'esm', logLevel: 'error', define: { 'import.meta.env': '{}' } });
const { answeredText, askOf, askText, keptOf, tryingOf, applyChoice, sidesOf } = await import('data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64'));

const deep = { id: 'd', line: '少问基础，直接往深里问', state: 'trying', session_id: 's', tryout: { ask: true, notice: '', question: { when: '上一场', saw: '你有5问讲得很展开', rank: 1 } } };
const plain = { id: 'p', line: '少用术语，换成平常话问', state: 'trying', session_id: 's', tryout: { ask: true, notice: '', question: { when: '前面有一场', saw: '你有2次追问题里的词是什么意思', rank: 0 } } };
const scene = { id: 'c', line: '换成具体场景来问', state: 'trying', session_id: 's', tryout: { ask: false, notice: '这一场会试一个新问法', question: null } };

test('a choice updates the restored setting on the same page', () => {
  const rows = [{ ...scene, state: 'on' }, { ...plain, state: 'off' }, { ...deep }];
  applyChoice(rows, { ...scene, state: 'off', related: [{ ...plain, state: 'on', tryout: null }] });
  assert.deepEqual(rows.map(row => row.state), ['off', 'on', 'trying']);
  assert.equal(rows[1].tryout, null);
});

test('assisted and revised answers are labelled separately', () => {
  const rows = ['helped', 'revised'].map(went => ({ used: true, question: '怎么处理？', went }));
  assert.deepEqual(sidesOf({ rows })[0].rows.map(row => row.went), ['提示后回答', '已更正']);
});

test('一次只问一条，听不懂的先问；点过的、照常试用的、别的场次的都不问', () => {
  assert.equal(askOf([deep, scene, plain]).id, 'p');
  assert.equal(askOf([deep, scene]).id, 'd');
  assert.equal(askOf([scene, { ...deep, state: 'on', tryout: null }, { ...plain, state: 'off', tryout: null }]), undefined);
  assert.equal(askOf([deep], '另一场'), undefined, '复盘页只问这一场看出来的');
  assert.equal(askOf([deep], 's').id, 'd');
  assert.equal(askOf([{ id: 'x', line: '', state: 'trying' }]), undefined, '旧返回里没有这一项也不报错');
});

test('先说看到了什么，再问要不要', () => {
  assert.equal(askText(deep, 'before'), '上一场你有5问讲得很展开。这场少问基础，直接往深里问，行吗？');
  assert.equal(askText(deep, 'after'), '这一场你有5问讲得很展开。下一场少问基础，直接往深里问，行吗？');
  assert.equal(askText(plain, 'book'), '前面有一场你有2次追问题里的词是什么意思。以后少用术语，换成平常话问，行吗？');
  for (const place of ['before', 'after', 'book']) assert.doesNotMatch(askText(deep, place) + askText(plain, place), /喜欢|偏好|习惯|想要/);
});

test('点完回一句准话，说清从哪一场起', () => {
  assert.equal(answeredText('on', 'before'), '好，这场就这样问。');
  assert.equal(answeredText('on', 'after'), '好，下一场起就这样问。');
  assert.equal(answeredText('off', 'before'), '好，照旧。这一条以后不再问你。');
  assert.equal(answeredText('trying', 'before'), '');
});

test('等他点头的不混进试用那几条；点完还看得到，能改回来', () => {
  assert.deepEqual(tryingOf([deep, scene, plain], { state: 'done' }, 's').map((i) => i.id), ['c']);
  const learning = { state: 'done', trying: [{ id: 'c', line: scene.line }], asking: [{ id: 'd', line: deep.line }] };
  assert.deepEqual(keptOf([deep, scene], learning, 's'), []);
  assert.deepEqual(keptOf([{ ...deep, state: 'off', tryout: null, session_id: '别处' }, scene], learning, 's').map((i) => i.id), ['d']);
});
