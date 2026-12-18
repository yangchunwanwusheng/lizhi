// 只模拟工作流就绪状态，其余步骤通过离线产品实例完成。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19113/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'msedge' });
const p = await browser.newPage();
const button = (name) => p.getByRole('button', { name, exact: true }).first();
const failures = [];
p.on('pageerror', (e) => failures.push(e.message));
p.setDefaultTimeout(14000);
let state = 'starting',
  requests = 0;
await p.route('**/api/system/ready', async (route) => {
  const response = await route.fetch(),
    info = await response.json();
  assert.equal(info.llm_configured, false);
  requests++;
  await route.fulfill({ json: { ...info, workflow_state: state, jiuwen_configured: state === 'ready' } });
});
try {
  await p.goto(url);
  await p.getByText(/正在启动面试官/).waitFor();
  await button('用示例项目体验').click();
  await p.locator('.agenda-open:enabled').waitFor();
  assert.ok(await button('开始面试').isDisabled());
  await p.getByPlaceholder(/检索由队友负责/).fill('不负责支付业务。');
  await button('保存档案').click();
  await p.getByText(/上次保存/).waitFor();
  state = 'unavailable';
  await button('重新检查').waitFor();
  assert.ok(await button('开始面试').isDisabled());
  state = 'ready';
  await button('重新检查').click();
  await p.getByRole('button', { name: '开始面试', exact: true, disabled: false }).waitFor();
  assert.ok(await button('开始面试').isEnabled());
  assert.equal(await p.getByPlaceholder(/检索由队友负责/).inputValue(), '不负责支付业务。');
  const before = requests;
  await p.waitForTimeout(1750);
  assert.equal(requests, before);
  assert.deepEqual(failures, []);
  console.log('PASS • edit while starting, safe failure, retry, stop polling when ready');
} finally {
  await browser.close();
}
