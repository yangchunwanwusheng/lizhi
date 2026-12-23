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
  requests = 0,
  hold;
await p.route('**/api/system/ready', async (route) => {
  const response = await route.fetch(),
    info = await response.json();
  assert.equal(info.llm_configured, false);
  requests++;
  await hold;
  await route.fulfill({ json: { ...info, workflow_state: state, jiuwen_configured: state === 'ready' } });
});
try {
  await p.goto(url);
  await p.getByText(/正在启动面试官/).waitFor();
  await button('用示例项目体验').click();
  await p.locator('.agenda-open:enabled').waitFor();
  assert.ok(await button('开始面试').isDisabled());
  await p.getByLabel('适用于所有项目的限制').fill('不负责支付业务。');
  await button('保存档案').click();
  await p.getByText(/上次保存/).waitFor();
  state = 'unavailable';
  await button('重新检查').waitFor();
  assert.ok(await button('开始面试').isDisabled());
  state = 'ready';
  await button('重新检查').click();
  await p.getByRole('button', { name: '开始面试', exact: true, disabled: false }).waitFor();
  assert.ok(await button('开始面试').isEnabled());
  assert.equal(await p.getByLabel('适用于所有项目的限制').inputValue(), '不负责支付业务。');
  const before = requests;
  await p.waitForTimeout(1750);
  assert.equal(requests, before);

  // 服务一就绪会再读一次投递列表。先发的那次早一步回来时，刷新复盘页不能被当成投递已经删除。
  await button('开始面试').click();
  await p.getByRole('textbox', { name: '你的回答' }).fill('我负责超时后的工具重试和去重。');
  const sent = p.waitForResponse((r) => r.url().endsWith('/answer'));
  await button('发送').click();
  assert.equal((await sent).status(), 200);
  await p.waitForFunction(() => !document.querySelector('.lz-input textarea')?.disabled);
  await button('结束').click();
  await button('确认结束').click();
  const session = () => p.evaluate(() => location.hash.split('/').slice(1, 4).join('/'));
  await p.waitForFunction(() => /^#\/report\/\w+\/\w+/.test(location.hash));
  const here = await session();
  let listed = 0,
    returned = 0,
    first,
    second;
  hold = new Promise((done) => (first = done));
  const overlap = new Promise((done) => (second = done));
  await p.route('**/api/studio/dossiers', async (route) => {
    const response = await route.fetch();
    if (listed++) {
      second();
      await new Promise((done) => setTimeout(done, 1500));
    } else {
      first();
      await overlap;
    }
    await route.fulfill({ response });
    returned++;
  });
  await p.reload();
  for (let i = 0; returned < 2 && i < 100; i++) await p.waitForTimeout(100);
  assert.equal(returned, 2, '两次读取要真的叠在一起');
  await button('准备新面试').waitFor();
  assert.equal(await session(), here);
  assert.equal(await p.getByText('这条投递已经删除', { exact: false }).count(), 0);
  assert.deepEqual(failures, []);
  console.log('PASS • edit while starting, safe failure, retry, stop polling when ready, reload a report meanwhile');
} finally {
  await browser.close();
}
