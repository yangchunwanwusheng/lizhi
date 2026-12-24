/** 从一句说错的话，走到“你心里的代码”，再到换一段代码考自己。需要接上真实模型的实例。 */
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';

const out = process.env.EVIDENCE_DIR;
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:18963/';
const said = process.env.SAID || '商品为空时会直接返回空字典，不会报错。';
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', headless: true });
const p = await browser.newPage({ viewport: { width: 1440, height: 940 } });
const errors = [];
p.on('pageerror', (error) => errors.push(error.message));
p.on('response', (res) => { if (res.status() >= 500) errors.push(res.status() + ' ' + res.url()); });
p.setDefaultTimeout(20000);
const btn = (name) => p.getByRole('button', { name, exact: true });
const shot = async (name) => {
  await p.waitForTimeout(350);
  if (out) await p.screenshot({ path: path.join(out, name + '.png'), fullPage: true });
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' 横向溢出');
};
try {
  await p.goto(url + '#/duel');
  const sample = p.getByRole('button', { name: new RegExp(process.env.SAMPLE || '同一请求只下一次单') });
  await btn('换一批').waitFor();
  for (let i = 0; i < 9 && !(await sample.count()); i++) await btn('换一批').click();
  await sample.click();
  await btn('我来说').click();
  await p.getByRole('textbox', { name: '你想说的话' }).fill(said);
  await btn('站得住').click();
  let began = Date.now();
  await p.locator('.duel-verdict[data-state="done"]').waitFor({ timeout: 120000 });
  console.log('结论', Date.now() - began, 'ms', await p.locator('.duel-part').first().getAttribute('data-kind'));
  await p.locator('.duel-belief').waitFor();
  await shot('01-正在猜');
  await p.locator('.duel-belief .mind-lines').waitFor({ timeout: 240000 });
  console.log('摆出来', Date.now() - began, 'ms');
  await shot('02-你心里的代码');
  await btn('就是这么以为的').click();
  await p.getByText('记进错位清单了').waitFor();
  await shot('03-记下了');
  // 换到别的代码里也会猜错的，可以马上换一段考；只在这段代码里成立的，明天还问这句话。
  await p.locator('.duel-belief').getByText(/也会猜错|明天面试官会拿这句话再考你/).waitFor({ timeout: 180000 });
  const travels = await btn('现在就换一段考我').count();
  console.log(travels ? '换到别的代码里也会猜错' : '只在这段代码里成立', Date.now() - began, 'ms');
  await shot('04-试过别的代码');
  if (travels) {
    await p.reload();
    await p.locator('.duel-belief .duel-kept').waitFor();
    await btn('现在就换一段考我').click();
    await p.locator('.mind-count').waitFor({ timeout: 60000 });
    await shot('05-换一段代码');
  }
  await p.goto(url + '#/gaps');
  await p.getByText('是从你的话里学来的').waitFor();
  await shot('06-错位清单');
  await p.setViewportSize({ width: 390, height: 844 });
  await shot('07-窄屏清单');
  await p.goBack();
  await p.goto(url + '#/duel');
  await p.locator('.mind-recent button').first().click();
  await p.locator('.mind-recent button').first().click();
  await p.locator('.duel-belief .mind-lines').waitFor();
  await shot('08-窄屏结论');
  assert.deepEqual(errors, []);
  console.log('PASS • 你心里的代码');
} catch (e) {
  console.log((await p.locator('body').innerText()).slice(0, 1800));
  if (out) await p.screenshot({ path: path.join(out, 'failed.png'), fullPage: true });
  throw e;
} finally {
  await browser.close();
}
