// 用虚拟设备和受控服务端事件检查断句、打断和断线，测试不连接计费服务。
import { chromium } from 'playwright';
import assert from 'node:assert/strict';

const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || 'msedge',
  args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'],
});
const page = await browser.newPage();
const url = process.env.PRODUCT_URL || 'http://127.0.0.1:18963/';
const button = (name) => page.getByRole('button', { name, exact: true });
page.setDefaultTimeout(13000);
let socket;
let sends = 0;
const errors = [];
page.on('pageerror', (error) => errors.push(error.message));
page.on('request', (request) => {
  if (request.url().endsWith('/answer')) sends++;
});
await page.route('**/api/studio/dossiers', async (route) => {
  const response = await route.fetch();
  const data = await response.json();
  assert.equal(data.ai, false, 'This test requires the isolated offline service');
  await route.fulfill({ json: { ...data, voice: true } });
});
await page.route('**/say', (route) => route.fulfill({ body: Buffer.alloc(24000 * 2 * 8) }));
await page.routeWebSocket('**/listen', (ws) => {
  socket = ws;
  ws.onMessage((data) => {
    if (typeof data === 'string' && JSON.parse(data).consent) ws.send(JSON.stringify({ type: 'ready' }));
  });
});
const speak = (text, type = 'final') => socket.send(JSON.stringify({ type, text }));
try {
  await page.goto(url);
  await button('用示例项目体验').click();
  await button('语音').click();
  await page.getByText(/同意将麦克风/).click();
  await button('开始面试').click();
  await button('打断').waitFor();
  speak('我想一下');
  await page.getByText(/可以继续说/).waitFor();
  await page.waitForTimeout(1700);
  assert.equal(sends, 0, 'thinking should not submit');
  speak('订单', 'partial');
  await page.waitForTimeout(850);
  assert.equal(sends, 0, 'partial transcripts never submit');
  speak('我们对订单使用幂等键。');
  await page.getByText(/第2问/).waitFor();
  assert.equal(sends, 1);
  await button('打断').waitFor();
  await button('打断').click();
  await button('更多').click();
  await button('改为手动交卷').click();
  const longPhrase = '我们先分析日志，再检查请求的唯一约束。'.repeat(35);
  speak(longPhrase, 'partial');
  await page.waitForFunction(() => {
    const node = document.querySelector('.lz-captions p');
    return (
      node && node.scrollHeight > node.clientHeight && node.scrollHeight - node.clientHeight - node.scrollTop < 3
    );
  });
  speak('第二轮草稿');
  await page.waitForTimeout(1300);
  assert.equal(sends, 1);
  speak('后半段从没确认', 'partial');
  await page.getByText(/后半段从没确认/).waitFor();
  await socket.close({ code: 1011, reason: 'isolated disconnection test' });
  await page.getByText(/连接已断开/).waitFor();
  const input = page.getByRole('textbox', { name: '你的回答' });
  assert.equal(await input.inputValue(), '第二轮草稿');
  await page.reload();
  await input.waitFor();
  assert.equal(await input.inputValue(), '第二轮草稿');
  await page.getByText(/后半段从没确认/).waitFor();
  await button('重说这题').click();
  await button('同意并开麦').click();
  await button('打断').waitFor();
  await button('打断').click();
  let sentText = '';
  page.on('request', (request) => {
    if (request.url().endsWith('/answer')) sentText = request.postDataJSON().answer;
  });
  speak('我想重新说明一下。');
  await page.getByText(/第3问/).waitFor();
  assert.equal(sentText, '我想重新说明一下。', 'unconfirmed text must not be merged after rejoin');
  assert.equal(sends, 2);
  assert.deepEqual(errors, []);
  console.log('PASS • interrupt, thinking, partial, one auto answer, manual choice, disconnect and reload');
} catch (error) {
  console.log('sends', sends, 'page errors', errors);
  console.log((await page.locator('body').innerText()).slice(-430));
  console.log(await page.evaluate(() => Object.entries(sessionStorage).filter(([k]) => k.startsWith('lz.trace.'))));
  throw error;
} finally {
  await browser.close();
}
