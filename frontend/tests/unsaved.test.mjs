// 档案和材料页里没保存的字，刷新回来还在；存过、换成示例、文件撤回以后就不该再冒出来。
import test from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { fileURLToPath } from 'node:url';

const store = new Map();
globalThis.localStorage = new Proxy({ getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) }, {
  ownKeys: () => [...store.keys()],
  getOwnPropertyDescriptor: (_, k) => (store.has(k) ? { enumerable: true, configurable: true, value: store.get(k) } : undefined),
});
const load = async (name) => {
  const { outputFiles } = await build({ entryPoints: [fileURLToPath(new URL('../src/product/' + name, import.meta.url))], bundle: true, write: false, format: 'esm', logLevel: 'error', define: { 'import.meta.env': '{}' } });
  return import('data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64'));
};
const { dropNew, heldTyped, heldUnsaved, keepTyped, keepUnsaved } = await load('unsaved.ts');
const { empty, sample } = await load('model.ts');

test('没保存过的档案，刷新回来接着填，存好就不留', () => {
  store.clear();
  const profile = { ...empty(), role: '后端开发', exclusions: '队友负责检索。' };
  keepUnsaved({ profile, mission: 'm1', version: '', base: '' });
  assert.equal(heldUnsaved().profile.exclusions, '队友负责检索。');
  assert.equal(heldUnsaved().mission, 'm1');
  keepTyped({ text: '我负责幂等处理。', links: '', review: true });
  assert.deepEqual(heldTyped(), { text: '我负责幂等处理。', links: '', review: true });
  dropNew();
  assert.equal(heldUnsaved(), undefined);
  assert.equal(heldTyped().text, '');
  keepUnsaved({ profile: empty(), mission: '', version: '', base: '' });
  assert.equal(store.size, 0, '什么都没填就不写');
});

test('已保存的投递只留改动，改回去就删掉，也不和别的投递串', () => {
  store.clear();
  const saved = { ...empty(), role: '后端开发', material_ids: ['f1'] }, base = JSON.stringify(saved);
  keepUnsaved({ profile: { ...saved, company: '星海' }, mission: 'm1', version: 'v1', base });
  assert.equal(heldUnsaved({ mission: 'm2', profile: saved }), undefined);
  assert.equal(heldUnsaved(), undefined);
  const held = heldUnsaved({ mission: 'm1', profile: saved });
  assert.deepEqual([held.profile.company, held.version, held.base], ['星海', 'v1', base]);
  keepUnsaved({ profile: saved, mission: 'm1', version: 'v1', base });
  assert.equal(heldUnsaved({ mission: 'm1', profile: saved }), undefined);
});

test('改动里引用的文件撤回了，这份改动不再拿出来', () => {
  store.clear();
  const saved = { ...empty(), role: '后端开发', material_ids: ['f1'] };
  keepUnsaved({ profile: { ...saved, education: '来自已撤回的简历' }, mission: 'm1', version: 'v1', base: JSON.stringify(saved) });
  assert.equal(heldUnsaved({ mission: 'm1', profile: { ...saved, material_ids: [] } }), undefined);
  assert.equal(store.size, 0, '本机也不留');
});

test('看示例不会冲掉本人打了一半的', () => {
  store.clear();
  keepUnsaved({ profile: { ...empty(), role: '后端开发' }, mission: '', version: '', base: '' });
  keepUnsaved({ profile: sample(), mission: 'demo', version: '', base: '' });
  assert.equal(heldUnsaved().profile.role, '后端开发');
  store.set('lz.prep.new', '{坏的');
  assert.equal(heldUnsaved(), undefined);
});
