// 不顶任何接口，在独立的离线实例上看页面本来的样子：没有新字段时照常面，键盘能走完，减少动态时不动。
import assert from 'node:assert/strict';
import path from 'node:path';
import { chromium } from 'playwright';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19345/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const dir = process.env.EVIDENCE_DIR;
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const errors = [];
let step = '';
try {
  assert.equal((await (await fetch(url + 'api/system/ready')).json()).llm_configured, false, '只在离线实例上跑');
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  const p = await context.newPage();
  p.setDefaultTimeout(+process.env.WAIT || 20000);
  p.on('pageerror', (e) => errors.push(step + ': ' + e.message));
  const button = (name) => p.getByRole('button', { name, exact: true }).first();
  const shoot = (name) => dir && p.screenshot({ path: path.join(dir, 'plain-' + name + '.png'), fullPage: name !== 'room', timeout: 60000 });
  const focused = () => p.evaluate(() => document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent?.trim());
  const moving = () => p.evaluate(() => document.getAnimations().filter((a) => a.playState === 'running' && a.effect?.getComputedTiming().iterations === Infinity).map((a) => a.effect.target?.className?.toString()));

  step = 'start';
  await p.goto(url);
  await button('用示例项目体验').click();
  await p.locator('.start-interview:enabled').waitFor();
  await p.locator('.start-interview').focus();
  await p.keyboard.press('Enter');
  await p.locator('.lz-room h1').waitFor();
  const mid = p.url().split('/room/')[1].split('/')[0];

  step = 'room';
  assert.equal(await p.locator('.room-shift, .room-aside, .check-card, .speech-tag').filter({ visible: true }).count(), 0, '没有新字段，就没有新的小标签');
  assert.ok(await p.locator('.lz-room h1').evaluate((h) => !!h.closest('[aria-live]') || !!document.querySelector('.lz-room [aria-live], .lz-room [role=status]')), '新问题会念出来');
  await shoot('room');
  const book = button('面试官的本子');
  await book.focus();
  await p.keyboard.press('Enter');
  await p.locator('.room-book').waitFor();
  await p.locator('.room-book').getByRole('button', { name: '面试官知道什么' }).focus();
  await p.keyboard.press('Enter');
  await p.locator('.room-book :is(.case-list li, .case-list [role=alert], .case-list > .lz-note:not([role=status]))').first().waitFor();
  console.log('本子里：' + (await p.locator('.room-book .case-list').innerText()).slice(0, 200));
  await p.keyboard.press('Escape');
  assert.equal(await p.locator('.room-book').count(), 0);
  assert.match(await focused(), /本子/, '收起后焦点回到按钮');
  const box = p.getByRole('textbox', { name: '你的回答' });
  await box.focus();
  await p.keyboard.type('我负责订单接口的重复请求处理，用请求号查一遍，处理过就返回旧结果。');
  const answered = p.waitForResponse((r) => r.url().endsWith('/answer'));
  await p.keyboard.press('Control+Enter');
  await answered;
  await p.locator('.room-controls .lz-secondary:enabled').first().waitFor();
  assert.deepEqual(await moving(), [], '减少动态时没有一直在动的东西');

  step = 'report';
  await p.locator('footer').getByRole('button', { name: '结束' }).click();
  await button('确认结束').click();
  await p.getByRole('tab', { name: '本场结论' }).focus();
  await p.keyboard.press('Enter');
  await p.waitForTimeout(1500);
  await shoot('report');
  console.log('复盘里：' + (await p.locator('main').innerText()).replace(/\s+/g, ' ').slice(0, 500));

  step = 'case';
  await p.goto(url + '#/case/' + mid);
  await p.getByRole('heading', { name: '面试官知道什么' }).waitFor();
  await p.locator(':is(.case-list li, .case-list [role=alert], .case-list > .lz-note:not([role=status]))').first().waitFor();
  await shoot('case');
  console.log('案卷页：' + (await p.locator('main').innerText()).replace(/\s+/g, ' ').slice(0, 500));
  assert.deepEqual(errors, []);
  console.log('ok');
} catch (e) {
  console.error('停在' + step, e);
  const page = browser.contexts()[0]?.pages()[0];
  if (dir && page) await page.screenshot({ path: path.join(dir, 'zz-plain-failed.png') }).catch(() => undefined);
  process.exitCode = 1;
} finally {
  await browser.close();
}
