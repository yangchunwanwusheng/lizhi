// 开场后一句没答就结束：复盘页要能照常打开、能换场次；从投递列表再进来时先看有作答的那场（#118）。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19340/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage({ viewport: { width: 1280, height: 900 } });
p.setDefaultTimeout(20000);
const errors = [];
p.on('pageerror', (e) => errors.push(e.message));
// 生产构建里渲染异常只进控制台，不会触发pageerror。
p.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
const btn = (name) => p.getByRole('button', { name, exact: true }).first();
const click = (name) => btn(name).click();
const empty = () => p.getByText('本场还没有已提交的回答。', { exact: true });
const review = () => p.getByRole('tablist', { name: '复盘内容' });
const picker = () => p.getByRole('combobox', { name: '选择场次' });
async function snap(name, options = {}) {
  await p.waitForTimeout(300);
  if (process.env.EVIDENCE_DIR)
    await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, '118-' + name + '.png'), fullPage: true, ...options });
}
async function end() {
  await click('结束');
  await click('确认结束');
}
try {
  await p.goto(url);
  await click('用示例项目体验');
  await click('开始面试');
  await p.getByRole('textbox', { name: '你的回答' }).fill('我负责超时后的工具重试和去重。');
  const sent = p.waitForResponse((r) => r.url().endsWith('/answer'));
  await click('发送');
  assert.equal((await sent).status(), 200);
  await p.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
  await end();
  await review().waitFor();
  const answered = await picker().count() ? await picker().inputValue() : '';
  assert.equal(answered, '', '第一场时只有一场，没有选择框');

  await click('准备新面试');
  await click('开始面试');
  await p.getByRole('textbox', { name: '你的回答' }).waitFor();
  await end();
  // 刚结束的这场就看这场，哪怕一句没答。
  await empty().waitFor();
  await btn('准备新面试').waitFor();
  const blank = await picker().inputValue();
  await snap('empty');
  assert.equal(await review().count(), 0, '没有回答就不摆三个空视图');
  await click('更多操作');
  await btn('备份原始数据（JSON）').waitFor();
  await p.keyboard.press('Escape');
  await p.reload();
  await empty().waitFor();
  assert.equal(await picker().inputValue(), blank, '刷新后还停在原场次');

  await p.getByRole('button', { name: '面试复盘', exact: true }).first().click();
  await click('复盘');
  await review().waitFor();
  const opened = await picker().inputValue();
  assert.notEqual(opened, blank, '从投递进来先看有作答的那场');
  await snap('history');
  await picker().selectOption(blank);
  await empty().waitFor();
  await picker().selectOption(opened);
  await review().waitFor();
  await picker().selectOption(blank);
  await empty().waitFor();
  await p.evaluate(() => (document.documentElement.dataset.theme = 'dark'));
  await snap('dark');
  await p.setViewportSize({ width: 390, height: 844 });
  await snap('narrow');
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), '390宽不横向滚动');
  assert.deepEqual(errors, []);
  console.log('PASS • 空场次复盘不白屏，能换场次，历史入口先看有作答的那场');
} catch (e) {
  console.log(errors, (await p.locator('body').innerText()).slice(0, 600));
  await snap('error');
  throw e;
} finally {
  await browser.close();
}
