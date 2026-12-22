// 本机离线Edge：受控PCM和听写，不向语音服务发送请求。
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import fs from 'node:fs';

const url = process.env.PRODUCT_URL || 'http://127.0.0.1:19461/';
assert.equal(new URL(url).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: 'msedge', args: ['--autoplay-policy=no-user-gesture-required'] });
const page = await browser.newPage();
const button = (name) => page.getByRole('button', { name, exact: true }).first();
const errors = [], answers = [];
page.on('request', req => { if (req.url().endsWith('/answer')) answers.push(req.postDataJSON()); });
let socket, step = 'entry';
page.setDefaultTimeout(12000);
page.on('pageerror', error => errors.push(error.message));
await page.addInitScript(() => {
  window.__speechEvents = []; window.__sayRequests = []; window.__failNext = false;
  const nativeFetch = window.fetch;
  const nativeStart = AudioBufferSourceNode.prototype.start;
  AudioBufferSourceNode.prototype.start = function (...args) {
    if (this.buffer) window.__speechEvents.push({ type: 'scheduled', time: performance.now(), duration: this.buffer.duration });
    return nativeStart.apply(this, args);
  };
  navigator.mediaDevices.getUserMedia = async () => {
    const ctx = new AudioContext(), dest = ctx.createMediaStreamDestination();
    return dest.stream;
  };
  window.fetch = function (url, init) {
    if (!String(url).endsWith('/say')) return nativeFetch.apply(this, arguments);
    const payload = JSON.parse(init.body), id = window.__sayRequests.length + 1;
    if (/^嗯/.test(payload.text)) return Promise.resolve(new Response('', { status: 503 })); // 这里只数题目的播报，不要停顿时的应声
    window.__sayRequests.push(payload);
    const fail = window.__failNext; window.__failNext = false;
    window.__speechEvents.push({ type: 'say', id, time: performance.now(), text: payload.text });
    const tone = new Int16Array(12000);
    for (let i = 0; i < tone.length; i++) tone[i] = Math.round(1000 * Math.sin(i / 12));
    const bytes = new Uint8Array(tone.buffer);
    const body = new ReadableStream({ start(controller) {
      controller.enqueue(bytes.slice());
      setTimeout(() => {
        try {
          controller.enqueue(fail ? new Uint8Array([1]) : bytes.slice());
          controller.close();
          window.__speechEvents.push({ type: fail ? 'bad_eof' : 'eof', id, time: performance.now() });
        } catch { /* 浏览器取消旧响应后不再投递 */ }
      }, 700);
    }});
    return Promise.resolve(new Response(body, { status: 200, headers: { 'content-type': 'application/octet-stream' } }));
  };
});
await page.route('**/api/studio/dossiers', async route => {
  const response = await route.fetch(), data = await response.json();
  assert.equal(data.ai, false);
  await route.fulfill({ json: { ...data, voice: true } });
});
await page.routeWebSocket('**/listen', ws => {
  socket = ws;
  ws.onMessage(msg => { if (typeof msg === 'string' && msg.includes('"consent"')) ws.send(JSON.stringify({type:'ready'})); });
});
try {
  const ready = await (await page.request.get(new URL('/api/system/ready', url).href)).json();
  assert.equal(ready.llm_configured, false); assert.equal(ready.jiuwen_configured, false);
  await page.goto(url); await button('用示例项目体验').click(); await button('语音').click();
  await page.getByText(/同意将麦克风/).click(); await button('开始面试').click();
  await button('重听').waitFor();
  const first = await page.evaluate(() => ({ events: window.__speechEvents, requests: window.__sayRequests }));
  assert.equal(first.requests.length, 1);
  assert.ok(first.events.find(e => e.type === 'scheduled').time < first.events.find(e => e.type === 'eof').time, '首次有声排程应早于完整接收');
  step = 'replay-interrupt';
  await button('重听').click(); await button('打断').waitFor();
  await page.waitForTimeout(80); await button('打断').click();
  assert.equal(await page.evaluate(() => window.__sayRequests.length), 1, '完整首播后重听不得再次请求合成');
  step = 'replay-again';
  await button('重听').click(); await button('重听').waitFor();
  assert.equal(await page.evaluate(() => window.__sayRequests.length), 1, '打断后再次重听仍使用完整原音频');
  step = 'pause-resume';
  const scheduledBeforePause = await page.evaluate(() => window.__speechEvents.filter(e => e.type === 'scheduled').length);
  await button('暂停').click(); await button('继续面试').waitFor();
  await button('继续面试').click();
  await page.waitForFunction(count => window.__speechEvents.filter(e => e.type === 'scheduled').length > count, scheduledBeforePause);
  await button('重听').waitFor();
  assert.equal(await page.evaluate(() => window.__sayRequests.length), 1, '同题暂停恢复应复用完整音频');
  step = 'new-question-incomplete';
  await page.evaluate(() => { window.__failNext = true; });
  socket.send(JSON.stringify({type:'final',id:'one',text:'我负责测试和重试。'}));
  await button('说完了').click(); await page.getByText(/第2问/).waitFor();
  assert.ok(answers[0].voice_playbacks.some(trace => trace.outcome === 'ended' && trace.completed_chars > 0), '缓存重播应保留已听完整进度');
  await page.getByText(/播报未完成/).waitFor();
  assert.equal(await page.evaluate(() => window.__sayRequests.length), 2, '换题必须合成新音频');
  step = 'incomplete-retry';
  await button('重听').click(); await button('重听').waitFor();
  assert.equal(await page.evaluate(() => window.__sayRequests.length), 3, '不完整音频不能缓存');
  const requests = await page.evaluate(() => window.__sayRequests);
  assert.notEqual(requests[0].text, requests[1].text); assert.equal(requests[1].text, requests[2].text);
  step = 'complete-retry-replay';
  await button('重听').click(); await button('重听').waitFor();
  assert.equal(await page.evaluate(() => window.__sayRequests.length), 3);
  step = 'interrupt-before-eof';
  socket.send(JSON.stringify({type:'final',id:'two',text:'我核对请求号。'}));
  await button('说完了').click(); await page.getByText(/第3问/).waitFor();
  await button('打断').waitFor(); await button('打断').click();
  await page.waitForTimeout(900);
  assert.equal(await page.evaluate(() => window.__sayRequests.length), 4);
  await button('重听').click(); await button('重听').waitFor();
  assert.equal(await page.evaluate(() => window.__sayRequests.length), 5, '完整接收前打断不能缓存');
  assert.deepEqual(errors, []);
  console.log('PASS • 首播流式、完整音频重听、再次打断、暂停恢复、换题、失败及接收中打断');
} catch (error) {
  console.error('FAIL step=' + step, error);
  if (process.env.EVIDENCE_DIR) await page.screenshot({path: process.env.EVIDENCE_DIR + '/failure.png', fullPage:true}).catch(() => {});
  process.exitCode = 1;
} finally {
  const state = await page.evaluate(() => ({events:window.__speechEvents,requests:window.__sayRequests})).catch(() => ({}));
  if (process.env.EVIDENCE_FILE) fs.writeFileSync(process.env.EVIDENCE_FILE, JSON.stringify({step,errors,answers,...state},null,2));
  await browser.close();
}
