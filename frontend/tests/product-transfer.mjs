// 在生产构建的隔离离线实例运行。模拟面试启动后替换静态资源，验证无需刷新即可由答题进入复盘。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';

const base = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(base).hostname, '127.0.0.1');
const browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || 'msedge'});
try {
  const page = await browser.newPage({viewport: {width: 1280, height: 800}});
  const ready = await (await page.request.get(new URL('api/system/ready', base).href)).json();
  assert.equal(ready.jiuwen_configured, false);
  const click = label => page.getByRole('button', {name: label, exact: true}).first().click();
  await page.goto(base);
  await click('用示例项目体验');
  await page.getByRole('button', {name: '开始面试', exact: true}).waitFor();
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.setBlockedURLs', {
    urls: ['*/assets/Report-*.js*', '*/assets/Report-*.css*', '*/assets/Room-*.js*', '*/assets/Room-*.css*'],
  });
  await click('开始面试');
  const answer = '我负责本地订单重复提交的检查，只在本地复现。';
  await page.getByLabel('你的回答').fill(answer);
  const submitted = page.waitForResponse(r => r.url().endsWith('/answer'));
  await click('发送');
  assert.equal((await submitted).status(), 200);
  await page.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
  await click('结束');
  const finished = page.waitForResponse(r => r.url().includes('interview-session') && r.request().method() === 'POST');
  await click('确认结束');
  assert.equal((await (await finished).json()).status, 'finished');
  await page.locator('.lz-report').waitFor();
  await page.getByText(answer, {exact: true}).first().waitFor();
  console.log('PASS • original answer survives transition after page asset rotation');
} finally {
  await browser.close();
}
