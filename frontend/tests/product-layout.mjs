// 窄屏、深色和放大时的版面：弹层底色、按钮位置、字号、对比度、能点的大小、发完一问光标还在。
// 真实页面和本机离线服务，不请求模型。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const errors = [];
const wrong = [];
const check = (ok, what, got = '') => { if (!ok) wrong.push(what + (got === '' ? '' : '：' + JSON.stringify(got))); };
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
const p = await context.newPage();
p.setDefaultTimeout(12000);
p.on('pageerror', (e) => errors.push(e.message));
const btn = (name) => p.getByRole('button', { name, exact: true }).first();
const snap = (name) => process.env.EVIDENCE_DIR && p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, name + '.png') });
const at = async (width, height, hash) => { await p.setViewportSize({ width, height }); if (hash !== undefined) await p.goto(url + hash); await p.waitForTimeout(250); };
/** 看得见的字小于12像素的、能点的矮于24像素的。 */
const small = () => p.evaluate(() => {
  const shown = (e) => e.getClientRects().length && e.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  const own = (e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim());
  const text = [...document.querySelectorAll('main *, .lz-room *, dialog[open] *')].filter((e) => shown(e) && own(e) && parseFloat(getComputedStyle(e).fontSize) < 12);
  const low = [...document.querySelectorAll('main :is(button, summary), .lz-room :is(button, summary, a.lz-link)')].filter((e) => shown(e) && e.getBoundingClientRect().height < 23.9);
  const name = (e) => e.textContent.trim().slice(0, 16);
  return { text: text.map(name), low: low.map(name) };
});
const tidy = async (where) => { const s = await small(); check(!s.text.length, where + '有小于12像素的字', s.text); check(!s.low.length, where + '有矮于24像素的按钮', s.low); };
try {
  await at(768, 1024, '');
  await btn('用示例项目体验').waitFor();
  await tidy('首页');
  await at(768, 1024, '#/find');
  await p.locator('.find-way').first().waitFor();
  await tidy('找错位');
  const lefts = await p.locator('.find-way').evaluateAll((all) => all.map((e) => Math.round(e.querySelector('.find-go button').getBoundingClientRect().left - e.querySelector('.find-pair').getBoundingClientRect().left)));
  check(lefts.every((x) => Math.abs(x) < 3), '找错位的主按钮没有和上面对齐', lefts);
  await snap('找错位-768');

  await at(390, 844, '');
  await btn('登录').click();
  const rule = p.locator('dialog[open] input').first();
  const cut = await rule.evaluate((e) => { const c = document.createElement('canvas').getContext('2d'); c.font = getComputedStyle(e).font; return c.measureText(e.placeholder).width - e.clientWidth + parseFloat(getComputedStyle(e).paddingLeft) * 2; });
  check(cut <= 0, '用户名里的提示放不下', Math.round(cut));
  await p.keyboard.press('Escape');

  await at(1440, 900);
  await btn('用示例项目体验').click();
  await btn('开始面试').waitFor();
  await p.getByText('调整环节').waitFor();
  await tidy('准备页');
  await btn('开始面试').click();
  const box = p.getByRole('textbox', { name: '你的回答' });
  await box.waitFor();
  await tidy('面试间');
  await box.focus();
  await p.keyboard.type('我负责超时后的重试和去重。');
  await p.keyboard.press('Control+Enter');
  await p.getByText('第2问').first().waitFor();
  await p.waitForTimeout(400);
  check(await box.evaluate((e) => e === document.activeElement), '发完一问，光标没有回到回答框');
  for (const colorScheme of ['light', 'dark']) {
    await p.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
    await btn('结束').click();
    const back = await p.locator('dialog.room-decision[open]').evaluate((e) => getComputedStyle(e).backgroundColor);
    const [r, g, b] = back.match(/[\d.]+/g).map(Number);
    check(colorScheme === 'dark' ? Math.max(r, g, b) < 90 : Math.min(r, g, b) > 240, colorScheme + '下结束确认的底色不对', back);
    await snap('结束确认-' + colorScheme);
    await p.keyboard.press('Escape');
  }
  await p.emulateMedia({ colorScheme: 'light', reducedMotion: 'reduce' });
  await btn('结束').click();
  await btn('确认结束').click();
  await p.getByRole('tab', { name: '本场结论' }).waitFor();

  await at(390, 844, '#/history');
  const card = p.locator('.lz-target').first();
  await card.waitFor();
  const drop = await card.locator('.target-drop').boundingBox(), title = await card.locator('h2').boundingBox();
  check(Math.abs(drop.y - title.y) < 24 && drop.x > title.x + title.width - 4, '往场的删除按钮另起了一行', { drop, title });
  await snap('往场-390');
  const mission = await p.evaluate(async () => { document.querySelector('.lz-target .lz-row button:nth-child(2)').click(); await new Promise((r) => setTimeout(r, 1200)); return location.hash; });
  assert.match(mission, /case/);
  assert.deepEqual(wrong, []);
  assert.deepEqual(errors, []);
  console.log('PASS • 弹层底色 • 按钮对齐 • 字号和点按大小 • 占位字放得下 • 发完一问接着打 • 往场不折行');
} finally {
  await browser.close();
}
