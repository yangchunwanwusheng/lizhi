import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import path from 'node:path';
const out = process.env.EVIDENCE_DIR;
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:18963/';
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge', headless: true });
const p = await browser.newPage({ viewport: { width: 1440, height: 920 } });
const errors = [];
p.on('pageerror', (error) => {
  errors.push(error.message);
  console.log('PAGE', error.message);
});
p.on('response', (res) => {
  if (res.status() >= 400) console.log(res.status(), res.url().split('/api/')[1]?.slice(0, 65));
});
p.setDefaultTimeout(12000);
const btn = (name) => p.getByRole('button', { name, exact: true });
const shot = async (name) => {
  await p.waitForTimeout(310);
  if (out) await p.screenshot({ path: path.join(out, name + '.png'), fullPage: true });
  assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), name + ' overflow');
};
try {
  await p.goto(url);
  await btn('准备面试').waitFor();
  await shot('01-首页');
  await p.setViewportSize({ width: 390, height: 844 });
  await shot('02-手机');
  await p.setViewportSize({ width: 1440, height: 950 });
  await btn('用示例项目体验').click();
  await btn('开始面试').waitFor();
  await shot('03-档案');
  await p.getByRole('button', { name: /3分钟/ }).click();
  await btn('开始面试').click();
  const input = p.getByRole('textbox', { name: '你的回答' });
  await input.waitFor();
  await shot('04-面试');
  await input.fill('我负责订单去重，使用数据库唯一约束。');
  await btn('暂停').click();
  await btn('继续面试').click();
  assert.match(await input.inputValue(), /订单去重/);
  await btn('发送').click();
  await p.getByText(/第2问/).waitFor({ timeout: 45000 });
  await shot('05-追问');
  await p.reload();
  await p.getByText(/第2问/).waitFor();
  await btn('结束').click();
  await btn('确认结束').click();
  await p.getByRole('tab', { name: '逐题回看' }).click();
  await btn('保存重答').waitFor();
  await p.getByPlaceholder(/再讲一次/).fill('唯一键由业务域与请求号组成，避免跨租户冲突。');
  await btn('保存重答').click();
  await p.locator('.comparison .pair p', { hasText: /^重答\s*唯一键/ }).waitFor();
  await shot('06-复盘');
  await btn('面试复盘').click();
  await btn('查看档案').click();
  await btn('复用档案，换个岗位').click();
  await btn('实战练习').click();
  await p.getByText('实战工作台', { exact: true }).waitFor();
  await shot('07-实战');
  assert.equal(errors.length, 0);
  console.log('PASS • product UI');
} catch (e) {
  console.log((await p.locator('body').innerText()).slice(-600));
  throw e;
} finally {
  await browser.close();
}
