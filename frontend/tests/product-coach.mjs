import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage({ viewport: { width: 1366, height: 900 } });
const button = (name) => p.getByRole('button', { name, exact: true }).first();
const click = (name) => button(name).click();
const dialog = p.locator('.plan-dialog');
const errors = [];
p.on('pageerror', (e) => errors.push(String(e)));
p.setDefaultTimeout(12000);
async function snap(file) {
  if (process.env.EVIDENCE_DIR)
    await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, 'coach-' + file + '.png') });
}
async function answer(text) {
  await p.getByRole('textbox', { name: '你的回答' }).fill(text);
  const wait = p.waitForResponse((r) => r.url().endsWith('/answer'));
  await click('发送');
  const r = await wait;
  assert.equal(r.status(), 200, await r.text());
  await p.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
  return r.json();
}
async function start() {
  await p.waitForFunction(() =>
    [...document.querySelectorAll('button')].some((b) => b.innerText.trim() === '开始面试' && !b.disabled),
  );
  const wait = p.waitForResponse(
    (r) => r.url().includes('/interview-session/') && r.request().postDataJSON()?.operation === 'start',
  );
  await click('开始面试');
  const r = await wait;
  assert.equal(r.status(), 200, await r.text());
  await p.locator('.lz-center h1').waitFor();
  return (await r.json()).agenda.plan;
}
async function finish() {
  await click('结束');
  await click('确认结束');
  await p.getByRole('tablist', { name: '复盘内容' }).waitFor();
}
async function open() {
  await p.locator('button.background').click();
  await dialog.waitFor();
  await dialog.getByRole('status').waitFor({ state: 'hidden' });
}
try {
  const status = await (await p.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(status.jiuwen_configured, false);
  await p.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await click('用示例项目体验');
  const original = await start();
  assert.equal(original.context_selection, undefined);
  await answer('在这个项目里我做了订单重试的并发测试。');
  const focus = await answer('我通过本地重放排查了写入过程。');
  await answer('这是后面才提过的第三段补充。');
  await finish();
  await p.getByRole('searchbox', { name: '搜索问题和回答' }).fill('本地重放');
  await p.locator('.lz-questions button').first().click();
  await click('保存为经历');
  await p.getByLabel('经历标题').fill('订单项目的一次取舍');
  await p.getByLabel('我的说明').fill('验证写入成功但响应超时的场景。');
  await click('确认保存经历');
  await p.getByText('已保存为经历', { exact: true }).waitFor();
  await click('下次练这个');
  await p.getByLabel('给自己的提醒（可选）').fill('我的备忘不进面试');
  await click('保存练习目标');
  await p.getByText(/已保存。下次准备面试/).waitFor();
  await click('从这里再面');
  await p.getByText('从原现场继续 · 3分钟', { exact: true }).waitFor();
  const branch = await start();
  assert.equal(branch.material.rehearsal.branch, true);
  assert.equal(branch.stages[0].opening, focus.question);
  assert(!JSON.stringify(branch).includes('后面才提过'));
  await answer('我写了模拟响应超时的脚本。');
  await finish();
  await p.getByText('这次的下一问', { exact: true }).waitFor();
  await snap('branch');
  await click('准备新面试');
  await open();
  await click('我的积累');
  await dialog.getByText('订单项目的一次取舍').waitFor();
  await click('先自己重答');
  await dialog.locator('button[aria-pressed=true]').filter({ hasText: '先自己重答' }).waitFor();
  await click('专项练习');
  await dialog.getByText('我的备忘不进面试').first().waitFor();
  await snap('practice');
  await p.setViewportSize({ width: 390, height: 844 });
  await snap('mobile');
  assert(await dialog.evaluate((d) => d.scrollWidth <= d.clientWidth + 1));
  await click('采用本场设置');
  const practice = await start();
  assert.equal(practice.context_selection.mode, 'practice');
  assert(!JSON.stringify(practice).includes('我的备忘'));
  assert.match(practice.stages[0].opening, /亲自/);
  await answer('我写了针对超时重试的并发脚本。');
  await finish();
  await p.locator('.past-target summary').click();
  assert.match(await p.locator('.past-target').innerText(), /我通过本地重放排查/);
  await snap('progress');
  await click('已讲清，完成目标');
  await p.getByText(/这项目标已完成/).waitFor();
  await click('准备新面试');
  await open();
  await click('专项练习');
  assert(await button('采用本场设置').isDisabled());
  await click('遗忘');
  await click('确认遗忘');
  await dialog.locator('article').waitFor({ state: 'hidden' });
  await click('下一面');
  await dialog.locator('input[type=checkbox]').first().check();
  await snap('handoff');
  await click('采用本场设置');
  const transfer = await start();
  assert.equal(transfer.context_selection.mode, 'continuation');
  assert.equal(transfer.context_selection.turns.length, 1);
  await answer('我想补充那次并发试验的选择。');
  await finish();
  await click('准备新面试');
  const fresh = await start();
  assert.equal(fresh.context_selection, undefined);
  assert.deepEqual(errors, []);
  console.log(
    'PASS · offline browser with real persistence: story, goal, branch, preference, retirement, forget, handoff, fresh',
  );
} catch (e) {
  await snap('error');
  console.error(errors, (await p.locator('body').innerText()).slice(-610));
  throw e;
} finally {
  await browser.close();
}
