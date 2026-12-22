import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage({ viewport: { width: 1440, height: 960 } });
const errors = [];
p.on('pageerror', (e) => errors.push(e.message));
const btn = (name) => p.getByRole('button', { name, exact: true }).first();
const click = (name) => btn(name).click();
async function snap(tag) {
  await p.waitForTimeout(310);
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), tag + ' overflow');
  if (process.env.EVIDENCE_DIR)
    await p.screenshot({ path: path.join(process.env.EVIDENCE_DIR, tag + '.png'), fullPage: true });
}
const color = (selector) =>
  p
    .locator(selector)
    .first()
    .evaluate((e) => getComputedStyle(e).backgroundColor);
const font = (selector) =>
  p
    .locator(selector)
    .first()
    .evaluate((e) => getComputedStyle(e).fontFamily);
p.setDefaultTimeout(19000);
try {
  const ready = await (await p.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(ready.llm_configured, false);
  await p.goto(url);
  await btn('准备面试').waitFor();
  const ink = await color('.lz-primary');
  const sans = await font('.lz');
  const urlInput = p.getByLabel('粘贴链接');
  assert.equal(await urlInput.evaluate((x) => getComputedStyle(x).borderTopWidth), '0px');
  assert.equal(await urlInput.evaluate((x) => getComputedStyle(x).resize), 'none');
  await snap('landing');
  await click('登录');
  await snap('account');
  await click('关闭');
  await click('用示例项目体验');
  await p.locator('.agenda-open:enabled').waitFor();
  await snap('dossier');
  await click('保存档案');
  await p.getByText(/上次保存/).waitFor();
  await click('实战练习');
  await p.locator('#wb-task').waitFor();
  assert.equal(await color('.pick-task .lz-primary'), ink);
  await snap('catalog');
  await click('开始练习');
  const editor = p.getByLabel('代码编辑器');
  await editor.waitFor();
  assert.equal(await color('.right-toolbar .btn-primary'), ink);
  assert.equal(await font('.wb-root'), sans);
  assert.match(await p.locator('.wb-root .logo').getAttribute('src'), /lizhi.svg/);
  const draft = (await editor.inputValue()) + '\n# 保存一处个人修改';
  await editor.fill(draft);
  await snap('code');
  await p.reload();
  await editor.waitFor();
  assert.equal(await editor.inputValue(), draft);
  await click('夜间模式');
  await p.locator('.wb-root.dark').waitFor();
  await p.waitForTimeout(460);
  await snap('code-night');
  await click('← 返回');
  await btn('继续练习').waitFor();
  await snap('unfinished');
  await click('面试准备');
  await btn('开始面试').waitFor();
  await click('复用档案，换个岗位');
  await p.getByLabel('公司', { exact: true }).fill('另一家示例公司');
  await click('保存档案');
  await p.getByText(/上次保存/).waitFor();
  await click('实战练习');
  await click('继续练习');
  await editor.waitFor();
  assert.equal(await editor.inputValue(), draft);
  await click('← 返回');
  await click('我的投递');
  await p.locator('.lz-target').first().waitFor();
  await snap('history');
  await p.goto(new URL('/?classic=1', url).href);
  await p.getByLabel('工作台导航').waitFor();
  await snap('advanced');
  await p.getByLabel('返回砺知首页').click();
  await btn('我的投递').waitFor();
  const guest = await browser.newPage({ viewport: { width: 1440, height: 960 } });
  await guest.goto(new URL('/?classic=1', url).href);
  await guest.locator('.entry-shell').waitFor();
  if (process.env.EVIDENCE_DIR)
    await guest.screenshot({ path: path.join(process.env.EVIDENCE_DIR, 'classic-login.png') });
  assert.deepEqual(errors, []);
  console.log('PASS • primary color, font, brand; reload and continue practice across applications; classic tools');
} catch (e) {
  console.error(errors, (await p.locator('body').innerText()).slice(-401));
  await snap('style-issue');
  throw e;
} finally {
  await browser.close();
}
