import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
import * as vue from 'vue';
import { compileScript, parse } from 'vue/compiler-sfc';
import * as turns from '../src/product/reviewTurns.ts';
import { sessionIndex } from '../src/product/sessionIndex.ts';

// 直接跑三个页面的脚本，标签页之间只传广播，接口按次返回。
function script(name) {
  const source = readFileSync(new URL('../src/product/' + name + '.vue', import.meta.url), 'utf8');
  const compiled = compileScript(parse(source).descriptor, { id: name }).content;
  const { outputText } = ts.transpileModule(compiled, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
  return new Function('exports', 'require', outputText);
}
const report = script('Report'), product = script('Product'), list = script('CaseList');
const snapshot = text => ({
  mission: { id: 'm' }, interview_timelines: [{ session_id: 'a' }, { session_id: 'b' }],
  interview_review: { turns: [] }, turns: [], session_markdown: { a: text, b: '另一场' },
});

function setup(t) {
  const scope = vue.effectScope(), channels = [], files = [], sent = [];
  const reads = [], caseReads = [], posts = [], responses = [];
  const api = { getStudioReport: async () => {
    const result = reads.shift();
    if (result instanceof Error) throw result;
    return result;
  } };
  const casefile = {
    read: async mission => { caseReads.push(mission); return { groups: [] }; },
    choose: async (_, id) => ({ id }),
  };
  class Channel {
    constructor(name) { this.name = name; channels.push(this); }
    postMessage(data) {
      sent.push(data);
      for (const other of channels) if (other !== this && other.name === this.name) other.onmessage?.({ data });
    }
  }
  const globals = { window: { addEventListener() {} }, BroadcastChannel: Channel, document: { createElement: () => ({ click() {} }) } };
  const prior = Object.keys(globals).map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]);
  Object.assign(globalThis, globals);
  t.mock.method(URL, 'createObjectURL', blob => { files.push(blob); return 'blob:download'; });
  t.after(() => {
    scope.stop();
    for (const [key, descriptor] of prior) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  });
  function tab(user = 1, mission = 'm') {
    const values = new Map();
    const imports = {
      vue: { ...vue, onMounted() {}, onBeforeUnmount() {}, provide: (key, val) => values.set(key, val), inject: key => values.get(key) },
      '../api': { api }, './sessionIndex': { sessionIndex }, './reviewTurns': turns, './reviewError': { reviewError: e => e.message },
      './casefile': { casefile, materials: rows => rows, can: item => item.state === 'on', caseChanges: 'changes' },
      './model': { empty: () => ({}), errText: e => e.message, post: path => { posts.push(path); return responses.shift(); } },
      './route': { createHistory() {}, format() {} },
      './unsaved': { heldUnsaved() {}, heldTyped: () => ({}) }, '../backdropDismiss': { createBackdropDismiss() {} },
      './mind': { emptyBook() {}, mind: { gaps: async () => [] } },
    };
    function mount(component, props) {
      const out = {};
      component(out, name => imports[name] || {});
      return scope.run(() => out.default.setup(props, { expose() {}, emit() {} }));
    }
    const app = mount(product, {});
    app.user.value = { id: user };
    app.mid.value = mission;
    return { review: (online = false) => mount(report, { mid: mission, sid: 'a', focus: 'records', online }), items: () => mount(list, { mission }) };
  }
  return { tab, reads, caseReads, files, sent, casefile, posts, responses };
}

for (const action of ['exportSession', 'exportAll', 'backup']) {
  test(action + ' waits after changes', async t => {
    const { tab, reads, files } = setup(t);
    const page = tab().review();
    reads.push(snapshot('已撤回的原话'), snapshot('新内容'), snapshot('新内容'));
    await page.load();
    await page[action]();
    assert.equal(files.length, 0);
    assert.equal(page.data.value.session_markdown.a, '新内容');
    assert.match(page.exportNotice.value, /材料有改动，已换成最新的/);
    await page[action]();
    assert.equal(reads.length, 0);
    assert.equal(files.length, 1);
    const body = await files[0].text();
    assert.doesNotMatch(body, /已撤回的原话/);
    assert.equal(body, action === 'backup' ? JSON.stringify(snapshot('新内容'), null, 2) :
      action === 'exportAll' ? '另一场\n---\n\n新内容' : '新内容');
  });
}

test('unverified exports stop', async t => {
  const { tab, reads, files } = setup(t);
  const page = tab().review();
  reads.push({ ...snapshot('笔记'), probes: { a: { checks: [{ quote: '撤回' }] } } }, snapshot('笔记'), new Error('连接中断'));
  await page.load();
  await page.backup();
  await page.exportSession();
  assert.equal(files.length, 0);
  assert.match(page.loadFailure.value, /未导出.*连接中断/);
});

test('refresh skips regrading', async t => {
  const { tab, reads, files, posts } = setup(t);
  const page = tab().review(true);
  const ready = snapshot('已更正');
  ready.interview_timelines[0].finished_at = '2026-01-01';
  ready.turns = [{ turn_id: 't', session_id: 'a', question: '怎么做？', answer: '重试。', answer_position: 1 }];
  reads.push({ ...ready, session_feedback: [{ session_id: 'a', turns: [], points: [] }] }, ready);
  await page.load();
  await page.exportSession();
  await vue.nextTick();
  assert.deepEqual(posts, []);
  assert.equal(files.length, 0);
});

test('late notes stay withdrawn', async t => {
  const { tab, reads, responses, posts } = setup(t);
  const page = tab().review(true);
  const initial = snapshot('旧回答');
  initial.interview_timelines[0].finished_at = '2026-01-01';
  reads.push(initial, snapshot('已撤回'));
  const pending = Promise.withResolvers();
  responses.push(pending.promise);
  await page.load();
  const coaching = page.coach();
  assert.equal(posts.length, 1);
  await page.backup();
  pending.resolve({ session_id: 'a', strength_quote: '旧回答' });
  await coaching;
  assert.deepEqual(page.cached.value, {});
});

test('unrelated edits keep drafts', async t => {
  const { tab, casefile } = setup(t);
  const item = { id: 'a', title: '原题', text: '答法', state: 'on' };
  let latest = item;
  casefile.read = async () => ({ groups: [{ items: [latest] }] });
  const source = tab().items(), page = tab().items();
  await vue.nextTick();
  page.edit(item);
  page.text.value = '写到一半';
  await source.choose({ id: 'b' }, 'mute');
  await vue.nextTick();
  assert.equal(page.text.value, '写到一半');
  latest = { ...item, state: 'withdrawn', text: '' };
  await source.choose(item, 'forget');
  await vue.nextTick();
  assert.equal(page.editing.value, '');
  assert.equal(page.text.value, '');
});

test('case changes cancel stale exports', async t => {
  const { tab, reads, files, caseReads, sent, casefile } = setup(t);
  const source = tab().items(), page = tab().review();
  tab().items();
  tab(2).items();
  tab(1, 'other').items();
  const pending = Promise.withResolvers();
  reads.push(snapshot('原话'), pending.promise);
  await page.load();
  const exporting = page.backup();
  const item = { id: 't', text: '原话', title: '题目' };
  for (const action of ['mute', 'use', 'correct', 'forget']) {
    reads.push(snapshot(action));
    await source.choose(item, action, '更正');
    await vue.nextTick();
    assert.equal(page.data.value.session_markdown.a, action);
  }
  pending.resolve(snapshot('原话'));
  await exporting;
  assert.equal(page.data.value.session_markdown.a, 'forget');
  assert.equal(files.length, 0);
  assert.equal(caseReads.length, 4 + 2 * 4);
  assert.deepEqual(sent, Array(4).fill({ user: 1, mission: 'm' }));
  casefile.choose = async () => { throw Error('无权操作'); };
  await source.choose(item, 'mute');
  assert.equal(sent.length, 4);
});
