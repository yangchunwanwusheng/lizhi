import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
import * as vue from 'vue';
import { compileScript, parse } from 'vue/compiler-sfc';

// 跑安排页本身的监听和防抖，预览接口按调用顺序回放。
function editor(planInterview) {
  const source = readFileSync(new URL('../src/product/AgendaEditor.vue', import.meta.url), 'utf8');
  const script = compileScript(parse(source).descriptor, { id: 'agenda' }).content;
  const { outputText } = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
  const imports = { vue, '../api': { api: { planInterview } }, './model': { profileFor: d => ({ role: d.role }) } };
  const out = {};
  new Function('exports', 'require', outputText)(out, name => imports[name] || {});
  return out.default;
}

test('readiness refreshes the edited plan', async (t) => {
  const { effectScope, nextTick, reactive } = vue;
  const callbacks = [];
  globalThis.window = { setTimeout: f => callbacks.push(f) };
  const scope = effectScope();
  t.after(() => { scope.stop(); delete globalThis.window; });
  const props = reactive({ mission: 'm', workflow: 'starting', duration: 10, format: {}, dossier: { role: '开发', projects: [] } });
  const stages = [{ id: 'knowledge', minutes: 6 }, { id: 'design', minutes: 4 }];
  const plans = [];
  const component = editor(async () => ({
    stages, options: stages, probes: { revisits: [], slip: { reason: '没有代码', stages: [] },
      check: { available: props.workflow === 'ready', reason: props.workflow === 'ready' ? '' : '还没有接入模型。' } },
  }));
  const state = scope.run(() => component.setup(props, { expose() {}, emit(name, value) { if (name === 'plan') plans.push(value); } }));
  await callbacks.shift()();
  await nextTick();
  assert.ok(state.absences.value.some(line => line.includes('还没有接入模型')));
  state.modified.value = true;
  state.stages.value = [{ id: 'design', minutes: 10 }];
  props.workflow = 'ready';
  await nextTick();
  assert.equal(callbacks.length, 1);
  await callbacks.shift()();
  await nextTick();
  assert.ok(!state.absences.value.some(line => line.includes('还没有接入模型')));
  assert.deepEqual(plans.at(-1).stages, [{ id: 'design', minutes: 10 }]);
  assert.equal(plans.at(-1).check, true);
});
