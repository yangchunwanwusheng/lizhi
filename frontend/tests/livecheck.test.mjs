// 当场核对：结论由面试官说出来之前，页面只说正在核对哪一句；问两分钟就停，看不见的时候不问。
import test, { mock } from 'node:test';
import assert from 'node:assert/strict';
import { caseOf, resultOf, tally, toldNow, unsettled, watchChecks } from '../src/product/livecheck.ts';

const item = (id, state) => ({ id, text: '话' + id, turn_id: 't' + id, state });
/** 往前走，每一步都让等着的请求先回来。 */
async function pass(ms) {
  for (let left = ms; left > 0; left -= 1000) { mock.timers.tick(1000); await new Promise((r) => setImmediate(r)); }
}
function setup(views, visible = () => true) {
  mock.timers.enable({ apis: ['setTimeout', 'Date'] });
  const shown = [];
  let asked = 0;
  const watch = watchChecks(async () => { const v = views[Math.min(asked++, views.length - 1)]; if (!v) throw new Error('404'); return v; }, (x) => shown.push(x.map((i) => i.id)), visible);
  return { watch, shown, asked: () => asked };
}
test.afterEach(() => mock.timers.reset());

test('跑着和跑完都一样显示，没结论和说过的不显示', async () => {
  const s = setup([{ listening: false, most: 2, items: [item('a', 'running'), item('b', 'done'), item('c', 'quiet'), item('d', 'told')] }]);
  s.watch.start();
  await pass(3000);
  assert.deepEqual(s.shown, [['a', 'b']]);
  s.watch.stop();
});
test('还在听就接着问，没有在跑的就不再问，两分钟到了收起', async () => {
  const s = setup([{ listening: true, items: [] }, { listening: false, items: [item('a', 'running')] }, { listening: false, items: [item('a', 'done')] }]);
  s.watch.start();
  await pass(11000);
  assert.equal(s.asked(), 3);
  assert.deepEqual(s.shown.at(-1), ['a']);
  await pass(60000);
  assert.equal(s.asked(), 3, '不会再变，不再问');
  await pass(60000);
  assert.deepEqual(s.shown.at(-1), []);
});
test('一直没跑完，最多问两分钟', async () => {
  const s = setup([{ listening: false, items: [item('a', 'running')] }]);
  s.watch.start();
  await pass(200000);
  assert.ok(s.asked() <= 30, String(s.asked()));
  assert.deepEqual(s.shown.at(-1), []);
});
test('页面不可见时不问，回来接着问；服务没有这个接口就停', async () => {
  let seen = false;
  const s = setup([{ listening: true, items: [] }, undefined], () => seen);
  s.watch.start();
  await pass(30000);
  assert.equal(s.asked(), 0);
  seen = true;
  await pass(30000);
  assert.equal(s.asked(), 2);
});
test('又答了一句从头计时，停了就不再问', async () => {
  const s = setup([{ listening: true, items: [] }]);
  s.watch.start();
  await pass(2000);
  s.watch.start();
  await pass(2000);
  assert.equal(s.asked(), 0);
  s.watch.stop();
  await pass(30000);
  assert.equal(s.asked(), 0);
});
test('说出来的那次核对留到他答完，中间要提示、问意思都还在', () => {
  const live_check = { id: 'k', kind: 'fails' }, told = { next_action: 'clarify', live_check };
  assert.equal(toldNow([told]), live_check);
  assert.equal(toldNow([told, { control: true, next_action: 'control' }, { next_action: 'wait' }, { next_action: 'clarify', decision: { help: { level: 1 } } }]), live_check);
  assert.equal(toldNow([told, { next_action: 'clarify', answer: '因为先判断了金额。' }]), undefined);
  assert.equal(toldNow([{ next_action: 'clarify' }]), undefined, '旧记录没有这个字段');
});
test('复盘里派了几句、有几句没结论，数目和记录对得上', () => {
  const sent = [item('a', 'told'), item('b', 'told'), item('c', 'quiet'), item('d', 'running')];
  assert.deepEqual(unsettled(sent, [{ id: 'a' }]).map((x) => x.id), ['b', 'c'], '说过“没跑出结论”的也算');
  assert.deepEqual(unsettled([], [{ id: 'a' }]), []);
  const twice = [{ ...item('a', 'quiet'), text: '重试三次', entry: 'retry' }, { ...item('b', 'told'), text: '重试三次', entry: 'retry' }, { ...item('c', 'quiet'), text: '重试三次', entry: 'send' }];
  assert.deepEqual(unsettled(twice, [{ id: 'b', text: '重试三次', entry: 'retry' }]).map((x) => x.id), ['c'], '同一句话再说一次跑出来了，前一次不再算没结论');
  assert.match(tally(1, 1), /有2句拿去真跑了一遍：1句有结果，有1句没跑出结论/);
  assert.match(tally(0, 1), /有1句拿去真跑了一遍，没跑出结论/);
  assert.doesNotMatch(tally(2, 0), /没跑出结论/);
});
test('有说成人话的就用，没有就用执行记录的原句', () => {
  assert.equal(caseOf({ scene: '', when: ['金额是0', '用户是新的'] }), '金额是0，并且用户是新的');
  assert.equal(caseOf({ scene: '金额填0时', when: ['amount是0'] }), '金额填0时');
  assert.equal(resultOf({ outcome: '', observed: '返回None' }), '返回None');
});
