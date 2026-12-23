// 开口就说是补充上一问的话记到上一问名下，不推进；复盘的那一问里能看到。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19340/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
page.setDefaultTimeout(15000);
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
const button = (name) => page.getByRole('button', { name, exact: true }).first();
const snap = async (name) => {
  if (!process.env.EVIDENCE_DIR) return;
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(process.env.EVIDENCE_DIR, '114-' + name + '.png'), fullPage: true });
};
const answer = async (text) => {
  await page.getByRole('textbox', { name: '你的回答' }).fill(text);
  const sent = page.waitForResponse((r) => r.url().endsWith('/answer'));
  await button('发送').click();
  const turn = await (await sent).json();
  await page.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
  return turn;
};
try {
  await page.goto(url);
  await button('用示例项目体验').click();
  await button('开始面试').click();
  await answer('我负责超时后的工具重试和去重。');
  const heading = page.locator('.lz-room h1');
  const current = await heading.innerText();
  const added = await answer('上一问我补充一下。请求号我会保留三天。');
  assert.equal(added.control, true);
  assert.equal(await heading.innerText(), current, '补充上一问不换题');
  await snap('supplement-room');
  const next = await answer('两个进程同时写入时，我靠数据库的唯一约束挡住。');
  assert.equal(next.question, current, '下一段仍记在当前这题上');
  await button('结束').click();
  await button('确认结束').click();
  const fold = page.locator('.turns-fold');
  await fold.waitFor();
  if (!(await fold.getAttribute('open') !== null)) await fold.locator(':scope > summary').click();
  await page.locator('.lz-questions button').first().click();
  const detail = page.locator('.lz-detail');
  await detail.getByRole('heading', { name: '后来补充' }).waitFor();
  assert.match(await detail.innerText(), /请求号我会保留三天/);
  await snap('supplement-report');
  await page.locator('.lz-questions button').nth(1).click();
  assert.doesNotMatch(await detail.innerText(), /保留三天/);
  assert.deepEqual(errors, []);
  console.log('PASS • 补充记在上一问，当前题不变');
} finally {
  await browser.close();
}
