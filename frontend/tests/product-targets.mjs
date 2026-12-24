import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const page = await browser.newPage({ viewport: { width: 1400, height: 910 } });
page.setDefaultTimeout(12000);
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
const button = (name) => page.getByRole('button', { name, exact: true }).first();
const click = (name) => button(name).click();
async function shot(label) {
  if (process.env.EVIDENCE_DIR)
    await page.screenshot({ path: path.join(process.env.EVIDENCE_DIR, label + '.png'), fullPage: true });
}
try {
  const health = await (await page.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(health.llm_configured, false);
  await page.goto(url);
  await click('用示例项目体验');
  await click('开始面试');
  const answer = page.getByRole('textbox', { name: '你的回答' });
  await answer.fill('中断前我主要负责提交后的重试。');
  await click('暂停');
  await click('稍后继续');
  await page.locator('.lz-target').first().waitFor();
  await page.reload();
  await page.getByRole('heading', { name: '面试复盘' }).waitFor();
  await click('继续面试');
  await click('继续面试');
  await answer.waitFor();
  assert.match(await answer.inputValue(), /中断前/);
  await page.reload();
  await answer.waitFor();
  assert.match(await answer.inputValue(), /中断前/);
  await click('发送');
  await page.getByText(/第2问/).waitFor();
  await click('结束');
  await click('确认结束');
  await button('保存重答').waitFor();
  await click('面试复盘');
  assert.equal(await button('进入面试').count(), 0);
  await click('查看档案');
  await click('复用档案，换个岗位');
  await page.getByLabel('公司', { exact: true }).fill('清河科技（示例）');
  await click('保存档案');
  await page.getByText(/上次保存/).waitFor();
  await click('面试复盘');
  const filter = page.getByRole('searchbox', { name: '搜索投递' });
  await filter.waitFor();
  const entries = page.locator('.lz-target');
  assert.equal(await entries.count(), 2);
  await shot('two-targets');
  await filter.fill('清河');
  assert.equal(await entries.count(), 1);
  // 没练过的投递只能看档案和案卷，没有复盘和继续面试，另有删除。
  assert.deepEqual(await entries.first().locator('button:not(.target-drop)').allInnerTexts(), ['查看档案', '面试官知道什么']);
  assert.equal(await entries.first().getByRole('button', { name: /删除投递/ }).count(), 1);
  await filter.fill('星海');
  assert.equal(await entries.count(), 1);
  await click('复盘');
  await page
    .getByText(/中断前我主要负责/)
    .first()
    .waitFor();
  // 单场复盘的标题里也有“面试复盘”，列表出来了才算回到列表。
  await click('面试复盘');
  await page.getByRole('heading', { name: '面试复盘', exact: true }).waitFor();
  await entries.first().waitFor();
  await page.reload();
  await page.getByRole('heading', { name: '面试复盘', exact: true }).waitFor();
  await entries.first().waitFor();
  assert.deepEqual(errors, []);
  console.log('PASS • resume from target, retained draft, reload, separate applications, explicit history landing');
} catch (e) {
  console.log(errors, (await page.locator('body').innerText()).slice(-450));
  await shot('target-issue');
  throw e;
} finally {
  await browser.close();
}
