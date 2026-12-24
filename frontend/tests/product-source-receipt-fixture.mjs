// 多条来源、撤回、更正及不完整执行的受控回归；不访问云。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
const origin = new URL(process.env.PRODUCT_URL || 'http://127.0.0.1:19942/');
assert.equal(origin.hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: 'msedge' });
const page = await browser.newPage({ viewport: { width: 390, height: 960 } });
const errors = [];
page.on('pageerror', (error) => errors.push(error.message));
let scenario = 'priority';
const check = (prediction, execution, matches, tests = []) => ({
  prediction, execution, matches_prediction: matches, tests, source_hash: '1234567890abcdef',
  passed_count: execution === 'completed' ? 1 : null, total_count: 2, feedback: '合成回执', snapshot: 'synthetic',
});
const failure = check('pass', 'completed', false, [
  { name: '第一处差别', passed: false, expected_preview: 'expected-A', actual_preview: 'actual-A' },
  { name: '第二处差别', passed: false, expected_preview: 'expected-B', actual_preview: 'actual-B' },
]);
const turn = (n, options = {}) => ({ session_id: 'main', turn_id: `t${n}`, stage_id: 'project',
  stage_title: '源码', question: `第${n}题虚构题面`, answer: `第${n}题虚构回答`, next_action: 'advance', ...options });
function rows() {
  if (scenario === 'missing') return [turn(1)];
  if (scenario === 'summary') return [turn(1, { source_check: check('pass', 'completed', false) })];
  if (scenario === 'retry-first') return [turn(1, { source_check: failure })];
  if (scenario === 'bound' || scenario === 'old') return [turn(1, { source_check: failure })];
  if (scenario === 'other') return [turn(1, { source_check: failure }), turn(2)];
  if (scenario === 'incomplete') return [turn(1, { source_check: check('fail', 'timeout', null, failure.tests) })];
  return [
    turn(1, { source_check: check('pass', 'completed', true) }),
    turn(2, { retracted: true, source_check: failure }),
    turn(3, { source_check: failure }),
    turn(4, { correction_of: 't3' }),
    turn(5, { source_check: check('fail', 'timeout', null) }),
    turn(6, { source_check: failure }),
  ];
}
const plan = { live: { kind: 'full' }, stages: [{ id: 'project', title: '源码' }], material: {}, profile: { role: '虚构岗位' } };
await page.route('**/*', (route) => {
  const target = new URL(route.request().url());
  if (target.origin !== origin.origin) return route.abort();
  if (target.pathname === '/api/studio/report/synthetic') return route.fulfill({ json: {
    turns: rows(), interview_review: { turns: [] }, interview_timelines: [{ session_id: 'main', plan, finished_at: '2026-01-01T00:00:00Z' }],
    session_notes: ['retry-first', 'bound', 'old', 'other'].includes(scenario) ? [{ session_id: 'main', schema_version: 'episode_review-v8',
      priority_turn: scenario === 'other' ? 't2' : 't1', strength_turn: null, reviewed_turns: ['t1', 't2'],
      priority: scenario === 'bound' ? '你预测全部通过。本场版本共运行2项，通过1项，与预测不同。' : '重看这道题。',
      strength: null, next_step: '先说你的判断。', example: null,
      insight: { kind: 'boundary', focus_quote: scenario === 'other' ? '第2题虚构回答' : '第1题虚构回答',
        support_turn: null, support_quote: null, effect: '仅覆盖这组样例。',
        ...(scenario === 'bound' || scenario === 'other' ? { source_receipt_bound: true } : {}) },
    }] : [], retry_notes: [],
  } });
  if (target.pathname.endsWith('/items')) return route.fulfill({ json: { items: scenario === 'retry-first'
    ? [{ kind: 'preference', status: 'active', payload: { order: 'retry_first' } }] : [] } });
  if (target.pathname.endsWith('/feedback')) return route.fulfill({ status: 503, json: { detail: '模型暂时没有返回结果。' } });
  if (target.pathname.startsWith('/api/approaches/')) return route.fulfill({ status: 404, json: { detail: '没有这一项。' } }); // 夹具没有面法，这一块不出现
  if (target.pathname.startsWith('/api/')) { errors.push(target.pathname); return route.abort(); }
  return route.continue();
});
try {
  await page.goto(new URL('/tests/report-fixture.html', origin).href);
  const card = page.locator('.source-comparison');
  const openCard = async () => {
    await page.getByRole('tab', { name: '证据与记录' }).click();
    await card.waitFor();
  };
  await openCard();
  assert.match(await card.locator('summary').innerText(), /第4问/, '排除撤回和被更正行，优先有效不一致项');
  assert.equal(await card.getAttribute('open'), null);
  assert.equal(await card.getByText('第一处差别', { exact: false }).isVisible(), false);
  await card.locator('summary').click();
  assert.match(await card.innerText(), /你的预测：全部通过/);
  assert.match(await card.innerText(), /1\/2项通过 · 与预测不同/);
  assert.match(await card.innerText(), /第一处差别 · 预期 expected-A，实际 actual-A/);
  assert.doesNotMatch(await card.innerText(), /第二处差别/);
  await card.getByRole('button', { name: '回看原话' }).click();
  assert.match(await page.locator('.lz-detail').innerText(), /第6题虚构回答/);
  await openCard();
  await card.getByRole('button', { name: '重答这题' }).click();
  assert.match(await page.locator('.lz-detail').innerText(), /第6题虚构题面/);
  assert.ok(await page.getByLabel('重答内容').evaluate((node) => node === document.activeElement));
  scenario = 'incomplete';
  await page.reload();
  await openCard();
  await card.locator('summary').click();
  assert.match(await card.innerText(), /你的预测：存在失败样例/);
  assert.match(await card.innerText(), /这次没有跑完/);
  assert.doesNotMatch(await card.innerText(), /项通过|与预测不同|第一处差别/);
  scenario = 'retry-first';
  await page.reload();
  await page.getByRole('button', { name: '从这里开始重答', exact: true }).waitFor();
  assert.equal(await page.locator('.practice-line').isVisible(), false, '先重答时不泄露教练建议');
  await openCard();
  assert.equal(await card.getAttribute('open'), null, '先重答时回执不自动展开');
  assert.equal(await card.getByText('第一处差别', { exact: false }).isVisible(), false);
  scenario = 'bound';
  await page.reload();
  await page.locator('.session-summary').getByText('用本场实测核对预测').waitFor();
  await openCard();
  await card.locator('summary').click();
  assert.match(await card.innerText(), /你的预测：全部通过[\s\S]*1\/2项通过/, '建议和回执不在同一屏，回执自己要说全');
  assert.match(await card.innerText(), /第一处差别 · 预期 expected-A，实际 actual-A/);
  assert.equal(await card.getByRole('button', { name: '重答这题' }).count(), 1);
  for (const variant of ['old', 'other']) {
    scenario = variant;
    await page.reload();
    await openCard();
    await card.locator('summary').click();
    assert.match(await card.innerText(), /你的预测：全部通过/);
    assert.match(await card.innerText(), /1\/2项通过/, '旧反馈或重点不在该题时保留真实计数');
  }
  scenario = 'summary';
  await page.reload();
  await openCard();
  await card.locator('summary').click();
  assert.match(await card.innerText(), /只留下了总的结果/);
  assert.doesNotMatch(await card.innerText(), /第一处差别|预期 expected-A/);
  scenario = 'missing';
  await page.reload();
  await page.getByRole('tab', { name: '证据与记录' }).click();
  await page.locator('.passage').waitFor();
  assert.equal(await card.count(), 0);
  assert.deepEqual(errors, []);
  console.log('PASS synthetic receipt priority, retraction, correction, first difference, focus, incomplete and absent');
} finally { await browser.close(); }
