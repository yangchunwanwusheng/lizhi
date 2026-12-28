import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
import * as vue from 'vue';
import { compileScript, parse } from 'vue/compiler-sfc';
import { renderToString } from 'vue/server-renderer';
import * as icons from 'lucide-vue-next';
import * as mind from '../src/product/mindText.ts';
import * as questions from '../src/product/sameQuestion.ts';

// 渲染真实题面，子组件只显示收到的文字。
function component(name) {
  const source = readFileSync(new URL(`../src/product/${name}.vue`, import.meta.url), 'utf8');
  const script = compileScript(parse(source).descriptor, { id: name, inlineTemplate: true }).content;
  const { outputText } = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
  const imports = { vue, 'lucide-vue-next': icons, './mind': mind, './sameQuestion': questions, './RichText.vue': { default: ({ text }) => text } };
  const out = {};
  new Function('exports', 'require', outputText)(out, (path) => imports[path] || {});
  return (props) => renderToString(vue.h(out.default, props));
}

test('a supported statement reports how many cases were tried', async () => {
  const render = component('DuelRound');
  for (const stance of [false, true]) {
    const item = { n: 0, text: '不会抛出异常', truth: true, matched: 6, stance };
    const html = await render({ round: { items: [item], done: false }, busy: '', kept: [] });
    assert.match(html, /试过的6种情形都是这样/);
    assert.doesNotMatch(html, /代码就是这样|这句其实是对的/);
  }
});

test('unasked lines remain visible without confirmed facts', async () => {
  const render = component('MindReveal');
  const session = {
    id: 'r', title: 'slots', verdict: { kind: 'aligned' }, coverage: { rows: [], unasked: [10, 14] },
    history: Array.from({ length: 3 }, () => ({ matched: true, conditions: [], sure: false })),
  };
  const html = await render({ session });
  assert.match(html, /问到的3题，你都没看错/);
  assert.match(html, /没问到第10、14行/);
  session.coverage.unasked = [];
  assert.doesNotMatch(await render({ session }), /没问到/);
});

test('review lists use the original question and keep the assisted label', async () => {
  const render = component('TurnList');
  const row = { turn_id: 'a', runs: [], question: '你会先看什么？', root: { question: '请介绍自己。', asked: '你会先看什么？', hint: 1 } };
  const html = await render({ rows: [row], current: 'a', stages: [], labels: {}, marks: {}, aided: ['a'], busy: false });
  assert.match(html, /请介绍自己。/);
  assert.match(html, /提示后答出/);
  assert.doesNotMatch(html, /你会先看什么/);
});
