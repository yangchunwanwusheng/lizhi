// 鼠标或焦点停在转写上时先不交卷，移开后重新计时（#114）。合成麦克风与识别事件，不向云端发送声音。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19340/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || 'msedge',
  args: ['--autoplay-policy=no-user-gesture-required', '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
});
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
page.setDefaultTimeout(15000);
const button = (name) => page.getByRole('button', { name, exact: true });
const packets = [], errors = [];
let socket;
page.on('pageerror', (e) => errors.push(e.message));
page.on('request', (r) => r.url().endsWith('/answer') && packets.push(r.postDataJSON()));
// 静音的麦克风：只测交卷计时，不让假设备的提示音被当成人声。
await page.addInitScript(() => {
  navigator.mediaDevices.getUserMedia = async () => new AudioContext().createMediaStreamDestination().stream;
});
await page.route('**/api/studio/dossiers', async (route) => {
  const response = await route.fetch();
  await route.fulfill({ json: { ...(await response.json()), voice: true } });
});
await page.route('**/say', (route) => route.fulfill({ status: 503 }));
await page.routeWebSocket('**/listen', (ws) => {
  socket = ws;
  ws.onMessage((msg) => {
    if (typeof msg === 'string' && msg.includes('"consent"')) ws.send(JSON.stringify({ type: 'ready' }));
  });
});
const asr = (id, text) => socket.send(JSON.stringify({ type: 'final', id, text }));
const captions = page.locator('.lz-captions');
async function asked(n) {
  for (let i = 0; packets.length < n && i < 100; ++i) await page.waitForTimeout(50);
  assert.equal(packets.length, n);
}
try {
  await page.goto(url);
  await button('用示例项目体验').click();
  await button('语音').click();
  await page.getByText(/同意将麦克风/).click();
  await button('开始面试').click();
  await captions.waitFor();
  await page.waitForTimeout(600);

  await page.mouse.move(2, 2);
  asr('a', '我负责超时以后的重试和去重。');
  await button('修正转写').hover();
  await page.waitForTimeout(3000);
  assert.equal(packets.length, 0, '鼠标停在按钮上不交');
  await captions.locator('p').hover();
  await page.waitForTimeout(1500);
  assert.equal(packets.length, 0, '鼠标停在转写上不交');
  if (process.env.EVIDENCE_DIR)
    await page.screenshot({ path: process.env.EVIDENCE_DIR + '/114-hold.png', fullPage: true });
  const left = Date.now();
  await page.mouse.move(2, 2);
  await asked(1);
  assert.ok(Date.now() - left >= 1100, '移开后重新计时');
  await page.getByText(/第2问/).waitFor();

  await captions.waitFor();
  asr('b', '我用请求号做幂等。');
  await button('修正转写').focus();
  await page.waitForTimeout(3000);
  assert.equal(packets.length, 1, '焦点在按钮上不交');
  await button('修正转写').blur();
  await asked(2);
  assert.deepEqual(errors, []);
  console.log('PASS • 看转写时不交卷，移开后重新计时');
} finally {
  await browser.close();
}
